# -*- coding: utf-8 -*-
from collections import defaultdict
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError

FOLLOWUP_STATUS = [
    ('in_need_of_action', 'In need of action'),
    ('with_overdue_invoices', 'With overdue invoices'),
    ('no_action_needed', 'No action needed'),
]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    followup_line_id = fields.Many2one('hitac.followup.line', string='Follow-up Level', copy=False,
                                       company_dependent=True)
    followup_next_action_date = fields.Date(string='Next Follow-up', copy=False, company_dependent=True)
    followup_responsible_id = fields.Many2one('res.users', string='Follow-up Responsible', copy=False,
                                              company_dependent=True)
    total_due = fields.Monetary(compute='_compute_followup_amounts', groups='account.group_account_invoice')
    total_overdue = fields.Monetary(compute='_compute_followup_amounts', groups='account.group_account_invoice')
    followup_status = fields.Selection(FOLLOWUP_STATUS, compute='_compute_followup_amounts',
                                       search='_search_followup_status',
                                       groups='account.group_account_invoice')
    followup_next_level_id = fields.Many2one('hitac.followup.line', compute='_compute_followup_amounts',
                                             groups='account.group_account_invoice')
    unreconciled_aml_ids = fields.One2many('account.move.line', compute='_compute_followup_amounts',
                                           groups='account.group_account_invoice')

    # ------------------------------------------------------------------
    # COMPUTE
    # ------------------------------------------------------------------

    def _followup_domain(self):
        return [
            ('partner_id', 'in', self.ids),
            ('company_id', 'child_of', self.env.company.id),
            ('account_id.account_type', '=', 'asset_receivable'),
            ('parent_state', '=', 'posted'),
            ('reconciled', '=', False),
            ('amount_residual', '!=', 0.0),
        ]

    def _followup_data(self):
        """{partner_id: {'due', 'overdue', 'max_overdue_days', 'lines'}} for commercial partners."""
        today = fields.Date.context_today(self)
        result = defaultdict(lambda: {'due': 0.0, 'overdue': 0.0, 'max_overdue_days': 0,
                                      'lines': self.env['account.move.line']})
        partners = self.commercial_partner_id
        if not partners.ids:
            return result
        amls = self.env['account.move.line'].search(partners._followup_domain())
        for aml in amls:
            data = result[aml.partner_id.commercial_partner_id.id]
            data['due'] += aml.amount_residual
            data['lines'] |= aml
            due_date = aml.date_maturity or aml.date
            if due_date < today and aml.amount_residual > 0:
                data['overdue'] += aml.amount_residual
                data['max_overdue_days'] = max(data['max_overdue_days'], (today - due_date).days)
        return result

    def _compute_followup_amounts(self):
        today = fields.Date.context_today(self)
        data = self._followup_data()
        levels = self.env['hitac.followup.line'].search([('company_id', '=', self.env.company.id)])
        for partner in self:
            values = data[partner.commercial_partner_id.id] if partner.commercial_partner_id.id in data else None
            if not values:
                partner.total_due = partner.total_overdue = 0.0
                partner.followup_status = 'no_action_needed'
                partner.followup_next_level_id = False
                partner.unreconciled_aml_ids = False
                continue
            commercial = partner.commercial_partner_id
            partner.total_due = values['due']
            partner.total_overdue = values['overdue']
            partner.unreconciled_aml_ids = values['lines']
            next_level = commercial._get_next_followup_level(levels, values['max_overdue_days'])
            partner.followup_next_level_id = next_level
            if values['overdue'] <= 0:
                partner.followup_status = 'no_action_needed'
            elif next_level and (not commercial.followup_next_action_date
                                 or commercial.followup_next_action_date <= today):
                partner.followup_status = 'in_need_of_action'
            else:
                partner.followup_status = 'with_overdue_invoices'

    def _get_next_followup_level(self, levels, max_overdue_days):
        """Next level to apply given the overdue days, or empty if none is due yet."""
        current = self.followup_line_id
        candidates = levels.filtered(lambda l: l.delay <= max_overdue_days
                                     and (not current or l.delay > current.delay))
        return candidates[:1]

    def _search_followup_status(self, operator, value):
        if operator not in ('in', 'not in'):
            return NotImplemented
        values = {value} if isinstance(value, str) else set(value)
        groups = self.env['account.move.line']._read_group([
            ('company_id', 'child_of', self.env.company.id),
            ('account_id.account_type', '=', 'asset_receivable'),
            ('parent_state', '=', 'posted'),
            ('reconciled', '=', False),
            ('partner_id', '!=', False),
        ], ['partner_id'])
        partners = self.browse([p.commercial_partner_id.id for (p,) in groups]).exists()
        matching = partners.filtered(lambda p: p.followup_status in values)
        if 'no_action_needed' in values:
            # Everything without open receivables is "no action needed" too
            others = partners - matching
            ids_domain = [('id', 'not in', others.ids)]
        else:
            ids_domain = [('id', 'in', matching.ids)]
        if operator == 'not in':
            ids_domain = ['!'] + ids_domain
        return ids_domain

    # ------------------------------------------------------------------
    # ACTIONS
    # ------------------------------------------------------------------

    def action_print_followup(self):
        partners = self.commercial_partner_id
        return self.env.ref('hitac_accounting.action_report_followup').report_action(partners)

    def action_send_followup(self):
        """Execute the next follow-up level now (manual)."""
        for partner in self.commercial_partner_id:
            if partner.total_overdue <= 0 and partner.total_due <= 0:
                raise UserError(_("%s has nothing due.", partner.display_name))
            partner._execute_followup(partner.followup_next_level_id or partner.followup_line_id, manual=True)
        return True

    def _execute_followup(self, level, manual=False):
        self.ensure_one()
        template = self.env.ref('hitac_accounting.email_template_followup', raise_if_not_found=False)
        email_sent = False
        if template and (manual or not level or level.send_email):
            if not self.email:
                if manual:
                    raise UserError(_("%s has no email address.", self.display_name))
            else:
                template.with_context(followup_level=level).send_mail(self.id, force_send=False)
                email_sent = True
        next_level = level._next_level() if level else self.env['hitac.followup.line']
        delay = (next_level.delay - level.delay) if (level and next_level) else 14
        self.write({
            'followup_line_id': level.id if level else self.followup_line_id.id,
            'followup_next_action_date': fields.Date.context_today(self) + timedelta(days=max(delay, 1)),
        })
        body = _("Follow-up \"%(level)s\" executed.", level=level.name if level else _('Manual'))
        if email_sent:
            body += ' ' + _("Statement sent by email.")
        self.message_post(body=body)
        return True

    def action_open_followup_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Overdue Items'),
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'domain': self.commercial_partner_id._followup_domain(),
            'context': {'create': False},
        }

    def _followup_message(self):
        self.ensure_one()
        level = self.env.context.get('followup_level') or self.followup_line_id or self.followup_next_level_id
        return level.description if level else ''

    @api.model
    def _cron_execute_followup(self):
        for company in self.env['res.company'].search([]):
            env_partner = self.with_company(company)
            partners = env_partner.search([('followup_status', 'in', ['in_need_of_action'])])
            for partner in partners:
                level = partner.followup_next_level_id
                if level and level.auto_execute:
                    partner._execute_followup(level)
            # Reset the level of customers who paid everything
            paid = env_partner.search([('followup_line_id', '!=', False)]).filtered(
                lambda p: p.total_overdue <= 0)
            paid.write({'followup_line_id': False, 'followup_next_action_date': False})
