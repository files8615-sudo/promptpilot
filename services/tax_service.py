"""
Tax Service — Component 10

GST / VAT / Sales Tax calculation for India and international markets.

India B2C:          18% GST (CGST 9% + SGST 9%)
India B2B same-state: 18% GST (CGST+SGST)
India B2B inter-state: 18% IGST
International:      0% (export of services — EXEMPT)
EU:                 VAT per customer country
US:                 delegate to Stripe Tax

SAC Code: 998314 — Software as a Service / IT services
Invoice:  PI-{YYYY}{MM}-{SEQ:06d}  e.g. PI-202605-000042
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

# Company's GSTIN and state code (update via env)
from config.settings import get_settings

settings = get_settings()
COMPANY_GSTIN       = settings.company_gstin
COMPANY_STATE_CODE  = settings.company_state_code
GST_RATE            = Decimal(str(settings.gst_rate))

# EU VAT rates per country (ISO 3166-1 alpha-2) — simplified subset
EU_VAT_RATES: dict[str, Decimal] = {
    "DE": Decimal("0.19"), "FR": Decimal("0.20"), "GB": Decimal("0.20"),
    "IT": Decimal("0.22"), "ES": Decimal("0.21"), "NL": Decimal("0.21"),
    "PL": Decimal("0.23"), "SE": Decimal("0.25"), "BE": Decimal("0.21"),
}

EU_COUNTRIES = set(EU_VAT_RATES.keys()) | {
    "AT", "BG", "CY", "CZ", "DK", "EE", "FI", "GR", "HR",
    "HU", "IE", "LT", "LU", "LV", "MT", "PT", "RO", "SI", "SK",
}


@dataclass
class TaxBreakdown:
    subtotal: Decimal
    tax_rate: Decimal
    tax_amount: Decimal
    total: Decimal
    tax_type: str       # GST | IGST | VAT | SALES_TAX | EXEMPT
    hsn_sac_code: str
    tax_country: Optional[str]
    tax_region: Optional[str]
    cgst: Optional[Decimal] = None   # half of GST for India B2C
    sgst: Optional[Decimal] = None   # half of GST for India B2C
    igst: Optional[Decimal] = None   # full GST for inter-state


class TaxService:

    def calculate(
        self,
        subtotal: Decimal,
        country: str,                          # ISO 3166-1 alpha-2
        region: Optional[str] = None,          # Indian state code e.g. "29" (Karnataka)
        customer_gstin: Optional[str] = None,  # B2B GSTIN
        hsn_sac_code: str = "998314",
    ) -> TaxBreakdown:
        """
        Calculate applicable tax for a transaction.

        India domestic:
          - B2B with GSTIN, same state → CGST+SGST (can claim input credit)
          - B2B with GSTIN, inter-state → IGST
          - B2C (no GSTIN) → CGST+SGST always
        International:
          - EU → VAT based on customer country
          - US → 0% (Stripe Tax handles at checkout)
          - Others → EXEMPT (export of services)
        """
        country = (country or "").upper().strip()

        if country == "IN":
            return self._india(subtotal, region, customer_gstin, hsn_sac_code)
        elif country in EU_COUNTRIES:
            return self._eu_vat(subtotal, country, hsn_sac_code)
        elif country == "US":
            return self._exempt(subtotal, country, region, hsn_sac_code, "SALES_TAX")
        else:
            return self._exempt(subtotal, country, region, hsn_sac_code, "EXEMPT")

    def _india(self, subtotal: Decimal, region: Optional[str],
               customer_gstin: Optional[str], hsn_sac_code: str) -> TaxBreakdown:
        tax_amount = (subtotal * GST_RATE).quantize(Decimal("0.01"))
        total = subtotal + tax_amount

        customer_state = self._gstin_state(customer_gstin)
        is_inter_state = (
            customer_state is not None
            and customer_state != COMPANY_STATE_CODE
        )

        if is_inter_state:
            return TaxBreakdown(
                subtotal=subtotal, tax_rate=GST_RATE,
                tax_amount=tax_amount, total=total,
                tax_type="IGST", hsn_sac_code=hsn_sac_code,
                tax_country="IN", tax_region=region,
                igst=tax_amount,
            )
        else:
            half = (tax_amount / 2).quantize(Decimal("0.01"))
            return TaxBreakdown(
                subtotal=subtotal, tax_rate=GST_RATE,
                tax_amount=tax_amount, total=total,
                tax_type="GST", hsn_sac_code=hsn_sac_code,
                tax_country="IN", tax_region=region,
                cgst=half, sgst=half,
            )

    def _eu_vat(self, subtotal: Decimal, country: str,
                hsn_sac_code: str) -> TaxBreakdown:
        rate = EU_VAT_RATES.get(country, Decimal("0.20"))
        tax_amount = (subtotal * rate).quantize(Decimal("0.01"))
        return TaxBreakdown(
            subtotal=subtotal, tax_rate=rate,
            tax_amount=tax_amount, total=subtotal + tax_amount,
            tax_type="VAT", hsn_sac_code=hsn_sac_code,
            tax_country=country, tax_region=None,
        )

    def _exempt(self, subtotal: Decimal, country: str, region: Optional[str],
                hsn_sac_code: str, tax_type: str) -> TaxBreakdown:
        return TaxBreakdown(
            subtotal=subtotal, tax_rate=Decimal("0"),
            tax_amount=Decimal("0"), total=subtotal,
            tax_type=tax_type, hsn_sac_code=hsn_sac_code,
            tax_country=country, tax_region=region,
        )

    @staticmethod
    def _gstin_state(gstin: Optional[str]) -> Optional[str]:
        """Extract 2-digit state code from GSTIN (first 2 chars)."""
        if gstin and len(gstin) >= 2:
            return gstin[:2]
        return None


_service: Optional[TaxService] = None

def get_tax_service() -> TaxService:
    global _service
    if _service is None:
        _service = TaxService()
    return _service
