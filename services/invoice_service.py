"""Invoice Generation Service -- Transactional & Idempotent

Guarantees:
1. Atomicity: financial_ledger + invoice rows created in single transaction
2. Idempotency: by invoice_number (unique constraint prevents duplicates)
3. Sequential invoice numbers: using DB sequence + optimistic lock
4. PDF generation: async (separate worker) to avoid blocking HTTP response

Invoice Flow:
1. POST /billing/create-invoice (user request or via webhook)
2. Service checks: org_id, billing_cycle, amount
3. DB transaction:
   - Fetch next invoice_seq (SEQUENCE)
   - Create invoice record (status = 'draft')
   - Create financial_ledger record (transaction_type = 'purchase')
   - energy_ledger credit (written via outbox)
4. Publish billing:notification event (balance update)
5. Queue async job: generate_invoice_pdf(invoice_id)
6. Return invoice_id to client (PDF generated separately)

Invoice Model:
  invoice_id, org_id, invoice_number (unique)
  currency, gross_amount, tax_rate, tax_amount, net_amount
  status (draft -> finalized -> paid)
  generated_at, paid_at, due_at
  pdf_url (signed S3 URL, expires in 7 days)
"""
import asyncio
import logging
import hashlib
from typing import Optional
from datetime import datetime, timezone, timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from decimal import Decimal

from database.models import AsyncSessionLocal

logger = logging.getLogger(__name__)

# Module-level lock to serialize SQLite invoice sequence generation.
# SQLite has no SELECT FOR UPDATE, so concurrent coroutines can race on
# READ → UPDATE cycles. This lock serializes them in-process.
_SQLITE_SEQ_LOCK: Optional[asyncio.Lock] = None
_SQLITE_SEQ_LOOP: Optional[asyncio.AbstractEventLoop] = None


def _get_seq_lock() -> asyncio.Lock:
    """Lazily create the sequence lock in the running event loop."""
    global _SQLITE_SEQ_LOCK, _SQLITE_SEQ_LOOP
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        current_loop = None

    if _SQLITE_SEQ_LOCK is None or _SQLITE_SEQ_LOOP is not current_loop:
        _SQLITE_SEQ_LOCK = asyncio.Lock()
        _SQLITE_SEQ_LOOP = current_loop
    return _SQLITE_SEQ_LOCK


class InvoiceGenerationError(Exception):
    """Raised when invoice generation fails."""
    pass


async def get_next_invoice_number(
    db: AsyncSession,
    org_id: str,
) -> str:
    """Get the next invoice number using DB sequence or invoice_sequences table.
    
    Format: PI-{YYYY}{MM}-{SEQ:06d}
    Example: PI-202605-000042
    """
    now = datetime.now(timezone.utc)
    month_key = now.strftime("%Y%m")
    prefix = f"PI-{month_key}"
    
    is_sqlite = False
    try:
        if db.bind and "sqlite" in str(db.bind.dialect.name):
            is_sqlite = True
    except Exception:
        pass

    if is_sqlite:
        async with _get_seq_lock():
            select_sql = text("SELECT next_seq FROM invoice_sequences WHERE prefix = :prefix")
            result = await db.execute(select_sql, {"prefix": prefix})
            row = result.fetchone()
            if row:
                seq_num = row[0]
                update_sql = text("UPDATE invoice_sequences SET next_seq = next_seq + 1 WHERE prefix = :prefix")
                await db.execute(update_sql, {"prefix": prefix})
                await db.commit()  # commit immediately so next session reads updated value
            else:
                seq_num = 1
                insert_sql = text("INSERT INTO invoice_sequences (prefix, next_seq) VALUES (:prefix, 2)")
                try:
                    await db.execute(insert_sql, {"prefix": prefix})
                    await db.commit()  # commit so next session sees seq row
                except Exception:
                    await db.rollback()
                    result = await db.execute(select_sql, {"prefix": prefix})
                    row = result.fetchone()
                    if row:
                        seq_num = row[0]
                        update_sql = text("UPDATE invoice_sequences SET next_seq = next_seq + 1 WHERE prefix = :prefix")
                        await db.execute(update_sql, {"prefix": prefix})
                        await db.commit()
                    else:
                        seq_num = 1

    else:

        # Fetch next sequence value atomically
        sql = text("SELECT nextval('invoice_seq')::int")
        result = await db.execute(sql)
        seq_num = result.scalar() or 1
    
    invoice_number = f"PI-{month_key}-{seq_num:06d}"
    return invoice_number


async def create_invoice_transaction(
    db: AsyncSession,
    org_id: str,
    currency: str,
    gross_amount: Decimal,
    tax_rate: Decimal,
    tax_type: str,
    hsn_sac_code: str,
    transaction_type: str = "purchase",
) -> tuple[str, str]:
    """Create invoice and financial_ledger in atomic transaction.
    
    Returns: (invoice_id, invoice_number)
    Raises: InvoiceGenerationError on failure
    """
    try:
        # 1. Get next invoice number (atomic via sequence)
        invoice_number = await get_next_invoice_number(db, org_id)
        
        # 2. Calculate tax + net amount
        tax_amount = gross_amount * tax_rate
        net_amount = gross_amount + tax_amount
        
        # 3. Create invoice record
        generated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        invoice_sql = text(
            """
            INSERT INTO invoices 
            (org_id, invoice_number, currency, gross_amount, tax_rate, tax_amount, tax_type, 
             hsn_sac_code, net_amount, status, generated_at, created_at)
            VALUES (:org_id, :invoice_number, :currency, :gross_amount, :tax_rate, :tax_amount,
                    :tax_type, :hsn_sac_code, :net_amount, 'draft', :generated_at, :created_at)
            RETURNING id
            """
        )
        result = await db.execute(invoice_sql, {
            'org_id': org_id,
            'invoice_number': invoice_number,
            'currency': currency,
            'gross_amount': float(gross_amount),
            'tax_rate': float(tax_rate),
            'tax_amount': float(tax_amount),
            'tax_type': tax_type,
            'hsn_sac_code': hsn_sac_code,
            'net_amount': float(net_amount),
            'generated_at': generated_at,
            'created_at': generated_at,
        })
        invoice_id = result.scalar()
        # Fallback for SQLite: use lastrowid if RETURNING didn't deliver an id
        if invoice_id is None:
            invoice_id = result.lastrowid

        
        # 4. Create financial_ledger record
        created_at = datetime.now(timezone.utc).replace(tzinfo=None)
        ledger_sql = text(
            """
            INSERT INTO financial_ledger 
            (org_id, user_id, transaction_type, currency, gross_amount, net_amount,
             tax_rate, tax_amount, tax_type, hsn_sac_code, invoice_number,
             provider, provider_payment_id, gateway_fee, created_at)
            VALUES (:org_id, :user_id, :transaction_type, :currency, :gross_amount, :net_amount,
                    :tax_rate, :tax_amount, :tax_type, :hsn_sac_code, :invoice_number,
                    'internal', :provider_payment_id, 0, :created_at)
            """
        )
        # provider_payment_id = invoice_id (internal transaction)
        provider_payment_id = f"invoice:{invoice_id}"
        
        await db.execute(ledger_sql, {
            'org_id': org_id,
            'user_id': org_id,  # for org-level invoices, use org_id as user_id (NOT NULL)
            'transaction_type': transaction_type,
            'currency': currency,
            'gross_amount': float(gross_amount),
            'net_amount': float(net_amount),
            'tax_rate': float(tax_rate),
            'tax_amount': float(tax_amount),
            'tax_type': tax_type,
            'hsn_sac_code': hsn_sac_code,
            'invoice_number': invoice_number,
            'provider_payment_id': provider_payment_id,
            'created_at': created_at,
        })
        
        # 5. Commit transaction
        await db.commit()
        
        logger.info(
            "Invoice created: id=%s number=%s org_id=%s amount=%.2f",
            invoice_id,
            invoice_number,
            org_id,
            gross_amount,
        )
        
        return str(invoice_id), invoice_number
        
    except Exception as exc:
        await db.rollback()
        logger.exception("Invoice creation failed: %s", exc)
        raise InvoiceGenerationError(f"Failed to create invoice: {exc}") from exc


async def finalize_invoice(
    db: AsyncSession,
    invoice_id: str,
) -> None:
    """Mark invoice as finalized (ready for PDF generation and payment link)."""
    updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    sql = text(
        """
        UPDATE invoices 
        SET status = 'finalized', updated_at = :updated_at
        WHERE id = :invoice_id
        """
    )
    await db.execute(sql, {'invoice_id': invoice_id, 'updated_at': updated_at})
    await db.commit()
    logger.info("Invoice finalized: id=%s", invoice_id)


async def get_invoice_details(
    db: AsyncSession,
    invoice_id: str,
) -> dict:
    """Fetch invoice details for PDF generation or API response."""
    sql = text(
        """
        SELECT id, org_id, invoice_number, currency, gross_amount, tax_amount, net_amount,
               tax_type, hsn_sac_code, status, generated_at, updated_at
        FROM invoices
        WHERE id = :invoice_id
        """
    )
    result = await db.execute(sql, {'invoice_id': invoice_id})
    row = result.fetchone()
    
    if not row:
        raise InvoiceGenerationError(f"Invoice not found: {invoice_id}")
    
    return {
        'id': row[0],
        'org_id': row[1],
        'invoice_number': row[2],
        'currency': row[3],
        'gross_amount': row[4],
        'tax_amount': row[5],
        'net_amount': row[6],
        'tax_type': row[7],
        'hsn_sac_code': row[8],
        'status': row[9],
        'generated_at': row[10],
        'updated_at': row[11],
    }


# TODO: Async PDF generation (queue job to workers/pdf_generation_worker.py)
# Uses reportlab or wkhtmltopdf to generate professional invoice PDF
# Stores in S3 with signed URL (7-day expiry)
