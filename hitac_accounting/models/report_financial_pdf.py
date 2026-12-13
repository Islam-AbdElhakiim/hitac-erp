# -*- coding: utf-8 -*-
from odoo import api, models


class ReportHitacFinancial(models.AbstractModel):
    _name = 'report.hitac_accounting.report_financial'
    _description = 'Financial Report PDF'

    @api.model
    def _get_report_values(self, docids, data=None):
        data = data or {}
        report = self.env['hitac.financial.report'].get_full_report(data.get('report_key'), data.get('options'))
        return {
            'doc_ids': docids,
            'report': report,
            'company': self.env.company,
        }
