# -*- coding: utf-8 -*-
from odoo import api, fields, models


class HitacFollowupLine(models.Model):
    _name = 'hitac.followup.line'
    _description = 'Payment Follow-up Level'
    _order = 'delay, id'
    _check_company_auto = True

    name = fields.Char(string='Action', required=True, translate=True)
    delay = fields.Integer(string='Due Days', required=True, default=15,
                           help="Number of days after the due date of the oldest overdue invoice "
                                "before this level is triggered.")
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    send_email = fields.Boolean(string='Send Email', default=True)
    auto_execute = fields.Boolean(string='Automatic',
                                  help="Executed automatically every day by the follow-up scheduler.")
    description = fields.Html(string='Message', translate=True,
                              default=lambda self: self.env._(
                                  "<p>Dear customer,</p><p>Our records indicate that some payments on your "
                                  "account are still due. Please find the details below.</p>"
                                  "<p>If the amount has already been paid, please disregard this notice. "
                                  "Otherwise, please forward us the total amount stated below.</p>"
                                  "<p>Best regards,</p>"))

    _company_delay_uniq = models.Constraint('UNIQUE(company_id, delay)',
                                            'Two follow-up levels can not have the same delay.')

    def _next_level(self):
        """Following level of the same company (or empty)."""
        self.ensure_one()
        return self.search([('company_id', '=', self.company_id.id), ('delay', '>', self.delay)], limit=1)
