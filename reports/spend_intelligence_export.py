import csv
import io
from typing import Dict, Any, List
from .spend_intelligence import SpendIntelligenceService

class SpendReportExporter:
    """
    Exports AI Spend Intelligence reports for Enterprise Procurement Teams.
    """
    
    def __init__(self, spend_service: SpendIntelligenceService):
        self.spend_service = spend_service
        
    async def generate_csv_report(self, org_id: str) -> str:
        """Generates a CSV string containing the ROI summary."""
        summary = await self.spend_service.get_org_roi_summary(org_id)
        
        output = io.StringIO()
        writer = csv.writer(output)
        
        # Write Headers
        writer.writerow(["Organization ID", "Period (Days)", "Total Spend (USD)", "Baseline Cost (USD)", "Total Savings (USD)", "ROI (%)"])
        
        # Write Data
        writer.writerow([
            summary["org_id"],
            summary["period_days"],
            f"{summary['total_spend_usd']:.2f}",
            f"{summary['baseline_projected_cost_usd']:.2f}",
            f"{summary['total_savings_usd']:.2f}",
            f"{summary['roi_percentage']:.1f}%"
        ])
        
        return output.getvalue()
        
    async def generate_pdf_report(self, org_id: str) -> bytes:
        """Stub for PDF generation (would use ReportLab or WeasyPrint)."""
        # In a real implementation, this generates a highly polished PDF report
        # with charts and graphs for the CFO.
        return b"%PDF-1.4... (Mock PDF Data)"
