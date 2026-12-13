# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class HitacBudget(models.Model):
    _name = 'hitac.budget'
    _description = 'Budget'
    _inherit = ['mail.thread']
    _order = 'date_from desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    user_id = fields.Many2one('res.users', string='Responsible', default=lambda self: self.env.user)
    date_from = fields.Date(required=True, tracking=True)
    date_to = fields.Date(required=True, tracking=True)
    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Open'),
        ('done', 'Done'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, tracking=True, copy=False)
    line_ids = fields.One2many('hitac.budget.line', 'budget_id', string='Budget Lines', copy=True)
    planned_amount = fields.Monetary(compute='_compute_totals')
    practical_amount = fields.Monetary(string='Achieved', compute='_compute_totals')

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        for budget in self:
            if budget.date_from > budget.date_to:
                raise ValidationError(_("The start date must precede the end date."))

    @api.depends('line_ids.planned_amount', 'line_ids.practical_amount')
    def _compute_totals(self):
        for budget in self:
            budget.planned_amount = sum(budget.line_ids.mapped('planned_amount'))
            budget.practical_amount = sum(budget.line_ids.mapped('practical_amount'))

    def action_confirm(self):
        self.write({'state': 'confirmed'})

    def action_done(self):
        self.write({'state': 'done'})

    def action_cancel(self):
        self.write({'state': 'cancelled'})

    def action_draft(self):
        self.write({'state': 'draft'})

    def action_open_lines(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Budget Analysis'),
            'res_model': 'hitac.budget.line',
            'view_mode': 'list,pivot,graph',
            'domain': [('budget_id', '=', self.id)],
        }


class HitacBudgetLine(models.Model):
    _name = 'hitac.budget.line'
    _description = 'Budget Line'
    _order = 'budget_id, sequence, id'
    _check_company_auto = True

    sequence = fields.Integer(default=10)
    budget_id = fields.Many2one('hitac.budget', required=True, ondelete='cascade', index=True)
    name = fields.Char(string='Budget Position', required=True)
    company_id = fields.Many2one(related='budget_id.company_id', store=True)
    currency_id = fields.Many2one(related='budget_id.currency_id')
    state = fields.Selection(related='budget_id.state', store=True)
    account_ids = fields.Many2many('account.account', string='Accounts', check_company=True,
                                   help="General accounts whose movements are compared with the budget.")
    analytic_account_id = fields.Many2one('account.analytic.account', string='Analytic Account',
                                          check_company=True)
    date_from = fields.Date(compute='_compute_dates', store=True, readonly=False, required=True, precompute=True)
    date_to = fields.Date(compute='_compute_dates', store=True, readonly=False, required=True, precompute=True)
    planned_amount = fields.Monetary(string='Budgeted', required=True, default=0.0)
    practical_amount = fields.Monetary(string='Achieved', compute='_compute_amounts')
    theoretical_amount = fields.Monetary(string='Theoretical', compute='_compute_amounts',
                                         help="Planned amount prorated to today.")
    percentage = fields.Float(string='Achievement (%)', compute='_compute_amounts')
    remaining_amount = fields.Monetary(string='Remaining', compute='_compute_amounts')

    @api.depends('budget_id.date_from', 'budget_id.date_to')
    def _compute_dates(self):
        for line in self:
            line.date_from = line.date_from or line.budget_id.date_from
            line.date_to = line.date_to or line.budget_id.date_to

    @api.constrains('account_ids', 'analytic_account_id')
    def _check_target(self):
        for line in self:
            if not line.account_ids and not line.analytic_account_id:
                raise ValidationError(_("Budget line %s needs accounts or an analytic account.", line.name))

    def _compute_amounts(self):
        today = fields.Date.context_today(self)
        for line in self:
            practical = line._get_practical_amount() if line.date_from and line.date_to else 0.0
            line.practical_amount = practical
            if line.date_from and line.date_to:
                if today >= line.date_to:
                    theoretical = line.planned_amount
                elif today < line.date_from:
                    theoretical = 0.0
                else:
                    total_days = (line.date_to - line.date_from).days + 1
                    theoretical = line.planned_amount * ((today - line.date_from).days + 1) / total_days
            else:
                theoretical = 0.0
            line.theoretical_amount = theoretical
            line.percentage = (practical / line.planned_amount * 100.0) if line.planned_amount else 0.0
            line.remaining_amount = line.planned_amount - practical

    def _get_domain(self):
        self.ensure_one()
        domain = [
            ('parent_state', '=', 'posted'),
            ('company_id', '=', self.company_id.id),
            ('date', '>=', self.date_from),
            ('date', '<=', self.date_to),
        ]
        if self.account_ids:
            domain.append(('account_id', 'in', self.account_ids.ids))
        else:
            domain.append(('account_id.internal_group', 'in', ('income', 'expense')))
        if self.analytic_account_id:
            domain.append(('analytic_distribution', 'in', [self.analytic_account_id.id]))
        return domain

    def _is_income(self):
        accounts = self.account_ids
        return bool(accounts) and all(a.internal_group == 'income' for a in accounts)

    def _get_practical_amount(self):
        """Achieved amount, positive for both revenues and expenses."""
        self.ensure_one()
        amls = self.env['account.move.line'].search(self._get_domain())
        total = 0.0
        analytic_id = str(self.analytic_account_id.id) if self.analytic_account_id else None
        for aml in amls:
            if analytic_id:
                share = sum(
                    pct for key, pct in (aml.analytic_distribution or {}).items()
                    if analytic_id in key.split(',')
                ) / 100.0
            else:
                share = 1.0
            total += aml.balance * share
        return -total if self._is_income() else total

    def action_open_items(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Items'),
            'res_model': 'account.move.line',
            'view_mode': 'list,form',
            'domain': self._get_domain(),
            'context': {'create': False},
        }
