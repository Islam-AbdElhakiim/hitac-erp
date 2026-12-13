# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError

LOCK_FIELDS = ('fiscalyear_lock_date', 'tax_lock_date', 'sale_lock_date', 'purchase_lock_date', 'hard_lock_date')


class HitacLockDatesWizard(models.TransientModel):
    _name = 'hitac.lock.dates.wizard'
    _description = 'Lock Dates'

    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    fiscalyear_lock_date = fields.Date(string='Global Lock Date',
                                       help="No entry can be created or modified up to this date.")
    tax_lock_date = fields.Date(string='Tax Return Lock Date',
                                help="No entry with taxes can be created or modified up to this date.")
    sale_lock_date = fields.Date(string='Sales Lock Date')
    purchase_lock_date = fields.Date(string='Purchases Lock Date')
    hard_lock_date = fields.Date(string='Hard Lock Date',
                                 help="Irreversible: this date can only be moved forward and allows no exception.")
    draft_entries_count = fields.Integer(compute='_compute_draft_entries_count')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        company = self.env['res.company'].browse(res.get('company_id')) or self.env.company
        for field in LOCK_FIELDS:
            if field in fields_list:
                res[field] = company[field]
        return res

    @api.depends('fiscalyear_lock_date', 'hard_lock_date', 'company_id')
    def _compute_draft_entries_count(self):
        for wizard in self:
            date = max(filter(None, [wizard.fiscalyear_lock_date, wizard.hard_lock_date]), default=None)
            wizard.draft_entries_count = self.env['account.move'].search_count([
                ('company_id', 'child_of', wizard.company_id.id),
                ('state', '=', 'draft'),
                ('date', '<=', date),
            ]) if date else 0

    def action_open_draft_entries(self):
        self.ensure_one()
        date = max(filter(None, [self.fiscalyear_lock_date, self.hard_lock_date]))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Draft Entries'),
            'res_model': 'account.move',
            'view_mode': 'list,form',
            'domain': [('company_id', 'child_of', self.company_id.id), ('state', '=', 'draft'),
                       ('date', '<=', date)],
        }

    def action_save(self):
        self.ensure_one()
        if not self.env.user.has_group('account.group_account_manager'):
            raise UserError(_("Only accounting administrators can change the lock dates."))
        company = self.company_id
        if company.hard_lock_date and (not self.hard_lock_date or self.hard_lock_date < company.hard_lock_date):
            raise UserError(_("The hard lock date is irreversible and can't be removed or moved backward."))
        vals = {field: self[field] for field in LOCK_FIELDS if self[field] != company[field]}
        if vals:
            company.sudo().write(vals)
        return {'type': 'ir.actions.act_window_close'}
