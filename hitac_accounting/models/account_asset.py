# -*- coding: utf-8 -*-
import datetime

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command
from odoo.tools import date_utils, float_is_zero


def _days360(start, end):
    """30/360 day count between two dates (both included)."""
    d1, d2 = min(start.day, 30), min(end.day, 30)
    return (end.year - start.year) * 360 + (end.month - start.month) * 30 + (d2 - d1) + 1


class AccountAsset(models.Model):
    _name = 'account.asset'
    _description = 'Asset'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'analytic.mixin']
    _order = 'acquisition_date desc, id desc'
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    state = fields.Selection([
        ('model', 'Model'),
        ('draft', 'Draft'),
        ('open', 'Running'),
        ('paused', 'On Hold'),
        ('close', 'Closed'),
        ('cancelled', 'Cancelled'),
    ], default='draft', required=True, copy=False, tracking=True, index=True)

    model_id = fields.Many2one(
        'account.asset', string='Asset Model', check_company=True,
        domain="[('state', '=', 'model'), ('company_id', '=', company_id)]")

    # Depreciation parameters
    method = fields.Selection([
        ('linear', 'Straight Line'),
        ('degressive', 'Declining'),
        ('degressive_then_linear', 'Declining then Straight Line'),
    ], string='Method', default='linear', required=True, tracking=True)
    method_number = fields.Integer(string='Duration', default=5, required=True,
                                   help="Number of depreciations needed to depreciate the asset.")
    method_period = fields.Selection([('1', 'Months'), ('12', 'Years')], string='Number of Months in a Period',
                                     default='12', required=True)
    method_progress_factor = fields.Float(string='Declining Factor', default=0.3)
    prorata_computation_type = fields.Selection([
        ('none', 'No Prorata'),
        ('constant_periods', 'Constant Periods'),
        ('daily_computation', 'Based on days per period'),
    ], string='Computation', default='constant_periods', required=True)
    prorata_date = fields.Date(string='Prorata Date', compute='_compute_prorata_date', store=True,
                               readonly=False, precompute=True,
                               help="Date from which the depreciation starts.")

    # Accounting
    account_asset_id = fields.Many2one('account.account', string='Fixed Asset Account', check_company=True,
                                       tracking=True)
    account_depreciation_id = fields.Many2one('account.account', string='Depreciation Account',
                                              check_company=True, tracking=True)
    account_depreciation_expense_id = fields.Many2one('account.account', string='Expense Account',
                                                      check_company=True, tracking=True)
    journal_id = fields.Many2one('account.journal', string='Journal', check_company=True,
                                 domain="[('type', '=', 'general')]",
                                 default=lambda self: self.env['account.journal'].search([
                                     *self.env['account.journal']._check_company_domain(self.env.company),
                                     ('type', '=', 'general')], limit=1))

    # Values
    acquisition_date = fields.Date(default=fields.Date.context_today, tracking=True)
    original_value = fields.Monetary(string='Original Value', tracking=True)
    salvage_value = fields.Monetary(string='Not Depreciable Value',
                                    help="Value expected at the end of the asset life (residual value).")
    original_move_line_ids = fields.Many2many('account.move.line', 'hitac_asset_move_line_rel', 'asset_id',
                                              'line_id', string='Journal Items', copy=False, check_company=True)
    depreciation_move_ids = fields.One2many('account.move', 'asset_id', string='Depreciation Lines')
    value_residual = fields.Monetary(string='Depreciable Value', compute='_compute_values', store=True)
    book_value = fields.Monetary(string='Book Value', compute='_compute_values', store=True)
    total_depreciated = fields.Monetary(string='Depreciated', compute='_compute_values', store=True)
    depreciation_entries_count = fields.Integer(compute='_compute_counts')
    posted_entries_count = fields.Integer(compute='_compute_counts')
    disposal_date = fields.Date(readonly=True, copy=False)
    asset_count = fields.Integer(compute='_compute_asset_count', string='Assets')
    note = fields.Html()

    _positive_duration = models.Constraint('CHECK(method_number > 0)', 'The duration must be positive.')

    # ------------------------------------------------------------------
    # COMPUTE
    # ------------------------------------------------------------------

    @api.depends('acquisition_date', 'prorata_computation_type', 'method_period', 'company_id')
    def _compute_prorata_date(self):
        for asset in self:
            if not asset.acquisition_date:
                asset.prorata_date = False
            elif asset.prorata_computation_type == 'none':
                asset.prorata_date = asset._period_start(asset.acquisition_date)
            else:
                asset.prorata_date = asset.acquisition_date

    @api.depends('original_value', 'salvage_value', 'depreciation_move_ids.state',
                 'depreciation_move_ids.asset_depreciation_amount')
    def _compute_values(self):
        for asset in self:
            posted = asset.depreciation_move_ids.filtered(lambda m: m.state == 'posted')
            depreciated = sum(posted.mapped('asset_depreciation_amount'))
            asset.total_depreciated = depreciated
            asset.value_residual = asset.original_value - asset.salvage_value - depreciated
            asset.book_value = asset.original_value - depreciated

    @api.depends('depreciation_move_ids.state')
    def _compute_counts(self):
        for asset in self:
            asset.depreciation_entries_count = len(asset.depreciation_move_ids)
            asset.posted_entries_count = len(asset.depreciation_move_ids.filtered(lambda m: m.state == 'posted'))

    def _compute_asset_count(self):
        data = dict(self.env['account.asset']._read_group(
            [('model_id', 'in', self.ids)], ['model_id'], ['__count']))
        for asset in self:
            asset.asset_count = data.get(asset, 0)

    # ------------------------------------------------------------------
    # ONCHANGE / CONSTRAINTS
    # ------------------------------------------------------------------

    @api.onchange('model_id')
    def _onchange_model_id(self):
        if self.model_id:
            self.write(self.model_id._model_values())

    @api.onchange('original_move_line_ids')
    def _onchange_original_move_line_ids(self):
        if self.original_move_line_ids:
            self.original_value = sum(self.original_move_line_ids.mapped('balance'))
            self.acquisition_date = min(self.original_move_line_ids.mapped('date'))
            if not self.account_asset_id:
                self.account_asset_id = self.original_move_line_ids[0].account_id

    @api.constrains('original_value', 'salvage_value', 'state')
    def _check_values(self):
        for asset in self:
            if asset.state == 'model':
                continue
            if asset.currency_id.compare_amounts(asset.salvage_value, asset.original_value) > 0:
                raise ValidationError(_("The not depreciable value can't exceed the original value."))
            if asset.original_value < 0:
                raise ValidationError(_("The original value of an asset must be positive."))

    # ------------------------------------------------------------------
    # PERIODS
    # ------------------------------------------------------------------

    def _period_end(self, date):
        """End of the depreciation period containing ``date``."""
        self.ensure_one()
        if self.method_period == '12':
            return self.company_id.compute_fiscalyear_dates(date)['date_to']
        return date_utils.end_of(date, 'month')

    def _period_start(self, date):
        self.ensure_one()
        if self.method_period == '12':
            return self.company_id.compute_fiscalyear_dates(date)['date_from']
        return date_utils.start_of(date, 'month')

    def _next_period_end(self, period_end):
        months = int(self.method_period)
        return date_utils.end_of(period_end + relativedelta(days=1) + relativedelta(months=months - 1), 'month')

    def _period_fraction(self, start, end):
        """Share of a full period covered by [start, end]."""
        period_start = self._period_start(end)
        if start <= period_start:
            return 1.0
        if self.prorata_computation_type == 'daily_computation':
            return ((end - start).days + 1) / ((end - period_start).days + 1)
        # constant_periods: 30/360 convention
        return _days360(start, end) / (30.0 * int(self.method_period))

    # ------------------------------------------------------------------
    # DEPRECIATION BOARD
    # ------------------------------------------------------------------

    def _depreciation_periods(self):
        """[(start, end, fraction)] covering the whole life of the asset."""
        self.ensure_one()
        start = self.prorata_date
        has_partial = start > self._period_start(start)
        periods = []
        period_start, period_end = start, self._period_end(start)
        for index in range(self.method_number + (1 if has_partial else 0)):
            fraction = self._period_fraction(period_start, period_end) if index == 0 else 1.0
            periods.append((period_start, period_end, fraction))
            period_start = period_end + relativedelta(days=1)
            period_end = self._next_period_end(period_end)
        return periods

    def _depreciation_schedule(self, already_depreciated=0.0, last_posted_date=None):
        """List of (date, amount) for the depreciations still to book.

        Periods ending on or before ``last_posted_date`` are considered booked;
        the remaining periods depreciate what is really left (total minus
        ``already_depreciated``), the last one absorbing rounding differences.
        """
        self.ensure_one()
        currency = self.currency_id
        total = self.original_value - self.salvage_value
        if currency.is_zero(total) or not self.prorata_date:
            return []

        linear_amount = total / self.method_number
        rate = self.method_progress_factor * int(self.method_period) / 12.0
        remaining = total - already_depreciated
        periods = self._depreciation_periods()
        schedule = []
        for index, (_start, end, fraction) in enumerate(periods):
            if last_posted_date and end <= last_posted_date:
                continue
            if currency.compare_amounts(remaining, 0.0) <= 0:
                break
            if self.method == 'linear':
                amount = linear_amount * fraction
            else:
                amount = remaining * rate * fraction
                if self.method == 'degressive_then_linear':
                    amount = max(amount, linear_amount * fraction)
            if index == len(periods) - 1:
                amount = remaining
            amount = currency.round(min(amount, remaining))
            if not currency.is_zero(amount):
                schedule.append((end, amount))
            remaining = currency.round(remaining - amount)

        if not currency.is_zero(remaining) and remaining > 0:
            # Life already elapsed (e.g. resumed after a pause): book the rest at the next period end.
            if schedule:
                schedule[-1] = (schedule[-1][0], schedule[-1][1] + remaining)
            else:
                schedule.append((self._period_end(last_posted_date + relativedelta(days=1))
                                 if last_posted_date else periods[-1][1], remaining))
        return schedule

    def _prepare_depreciation_move(self, date, amount, label=None):
        self.ensure_one()
        if not (self.account_depreciation_id and self.account_depreciation_expense_id and self.journal_id):
            raise UserError(_("Set the depreciation accounts and the journal on asset %s.", self.name))
        label = label or _('%s: Depreciation', self.name)
        return {
            'move_type': 'entry',
            'date': date,
            'journal_id': self.journal_id.id,
            'ref': label,
            'asset_id': self.id,
            'asset_depreciation_amount': amount,
            'auto_post': 'at_date',
            'line_ids': [
                Command.create({
                    'name': label,
                    'account_id': self.account_depreciation_id.id,
                    'balance': -amount,
                }),
                Command.create({
                    'name': label,
                    'account_id': self.account_depreciation_expense_id.id,
                    'balance': amount,
                    'analytic_distribution': self.analytic_distribution,
                }),
            ],
        }

    def compute_depreciation_board(self):
        for asset in self:
            if asset.state not in ('draft', 'open'):
                continue
            drafts = asset.depreciation_move_ids.filtered(lambda m: m.state == 'draft')
            drafts.with_context(force_delete=True).unlink()
            posted = asset.depreciation_move_ids.filtered(
                lambda m: m.state == 'posted' and m.asset_move_type == 'depreciation')
            last_date = max(posted.mapped('date')) if posted else None
            schedule = asset._depreciation_schedule(sum(posted.mapped('asset_depreciation_amount')), last_date)
            if schedule:
                self.env['account.move'].create([asset._prepare_depreciation_move(d, a) for d, a in schedule])
        return True

    # ------------------------------------------------------------------
    # ACTIONS
    # ------------------------------------------------------------------

    def validate(self):
        for asset in self:
            if asset.state != 'draft':
                continue
            if not asset.account_asset_id:
                raise UserError(_("Set the fixed asset account on %s.", asset.name))
            asset.state = 'open'
            asset.compute_depreciation_board()
            asset._post_due_depreciations()
            asset.message_post(body=_("Asset confirmed."))
        return True

    def _post_due_depreciations(self):
        today = fields.Date.context_today(self)
        due = self.depreciation_move_ids.filtered(lambda m: m.state == 'draft' and m.date <= today)
        if due:
            due._post()

    def action_set_to_draft(self):
        for asset in self:
            if asset.depreciation_move_ids.filtered(lambda m: m.state == 'posted'):
                raise UserError(_("You can't reset an asset with posted entries to draft. "
                                  "Pause or dispose it instead."))
            asset.depreciation_move_ids.with_context(force_delete=True).unlink()
            asset.state = 'draft'
        return True

    def action_pause(self):
        for asset in self.filtered(lambda a: a.state == 'open'):
            asset.depreciation_move_ids.filtered(lambda m: m.state == 'draft').with_context(
                force_delete=True).unlink()
            asset.state = 'paused'
            asset.message_post(body=_("Asset paused."))
        return True

    def action_resume(self):
        for asset in self.filtered(lambda a: a.state == 'paused'):
            asset.state = 'open'
            asset.compute_depreciation_board()
            asset.message_post(body=_("Asset resumed."))
        return True

    def action_cancel(self):
        for asset in self:
            if asset.depreciation_move_ids.filtered(lambda m: m.state == 'posted'):
                raise UserError(_("An asset with posted entries can't be cancelled: dispose it instead."))
            asset.depreciation_move_ids.with_context(force_delete=True).unlink()
            asset.state = 'cancelled'
        return True

    def action_open_sell_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Dispose / Sell Asset'),
            'res_model': 'hitac.asset.sell.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_asset_id': self.id},
        }

    def action_open_entries(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Entries'),
            'res_model': 'account.move',
            'view_mode': 'list,form',
            'domain': [('asset_id', '=', self.id)],
            'context': {'create': False},
        }

    def action_open_assets(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assets'),
            'res_model': 'account.asset',
            'view_mode': 'list,form',
            'domain': [('model_id', '=', self.id)],
        }

    def action_save_model(self):
        self.ensure_one()
        model = self.copy({'name': self.name, 'state': 'model', 'original_value': 0.0, 'salvage_value': 0.0,
                           'model_id': False, 'acquisition_date': False})
        self.model_id = model
        return True

    # ------------------------------------------------------------------
    # DISPOSAL
    # ------------------------------------------------------------------

    def _dispose(self, date, invoice_line=None, gain_account=None, loss_account=None):
        """Stop the depreciation at ``date`` and remove the asset from the books."""
        self.ensure_one()
        if self.state not in ('open', 'paused'):
            raise UserError(_("Only running or paused assets can be disposed."))
        currency = self.currency_id
        moves = self.depreciation_move_ids
        posted = moves.filtered(lambda m: m.state == 'posted')
        if posted and max(posted.mapped('date')) > date:
            raise UserError(_("Depreciations are already posted after %s; reverse them first.", date))

        # Depreciate up to the disposal date (prorata of the running period)
        drafts = moves.filtered(lambda m: m.state == 'draft').sorted('date')
        due = drafts.filtered(lambda m: m.date <= date)
        running = (drafts - due)[:1]
        prorata_amount = 0.0
        if running:
            previous_end = max((posted | due).mapped('date')) if (posted | due) else self.prorata_date - relativedelta(
                days=1)
            period_days = (running.date - previous_end).days
            elapsed = (date - previous_end).days
            if period_days > 0 and elapsed > 0:
                prorata_amount = currency.round(running.asset_depreciation_amount * elapsed / period_days)
        (drafts - due).with_context(force_delete=True).unlink()
        if due:
            due._post()
        if not currency.is_zero(prorata_amount):
            self.env['account.move'].create(self._prepare_depreciation_move(date, prorata_amount))._post()

        # Disposal entry
        depreciated = sum(self.depreciation_move_ids.filtered(
            lambda m: m.state == 'posted').mapped('asset_depreciation_amount'))
        label = _('%s: Disposal', self.name) if not invoice_line else _('%s: Sale', self.name)
        lines = [
            Command.create({'name': label, 'account_id': self.account_asset_id.id, 'balance': -self.original_value}),
        ]
        if not currency.is_zero(depreciated):
            lines.append(Command.create({'name': label, 'account_id': self.account_depreciation_id.id,
                                         'balance': depreciated}))
        sale_amount = 0.0
        if invoice_line:
            sale_amount = -invoice_line.balance
            lines.append(Command.create({'name': label, 'account_id': invoice_line.account_id.id,
                                         'balance': sale_amount}))
        difference = currency.round(self.original_value - depreciated - sale_amount)
        if not currency.is_zero(difference):
            account = loss_account if difference > 0 else gain_account
            if not account:
                raise UserError(_("Set the gain and loss accounts to dispose of the asset."))
            lines.append(Command.create({'name': label, 'account_id': account.id, 'balance': difference}))
        move = self.env['account.move'].create({
            'move_type': 'entry',
            'date': date,
            'journal_id': self.journal_id.id,
            'ref': label,
            'asset_id': self.id,
            'asset_move_type': 'sale' if invoice_line else 'disposal',
            'asset_depreciation_amount': 0.0,
            'line_ids': lines,
        })
        move._post()
        self.write({'state': 'close', 'disposal_date': date})
        self.message_post(body=_("Asset closed: %s", move._get_html_link()))
        return move

    # ------------------------------------------------------------------
    # MODELS
    # ------------------------------------------------------------------

    def _model_values(self):
        self.ensure_one()
        return {
            'method': self.method,
            'method_number': self.method_number,
            'method_period': self.method_period,
            'method_progress_factor': self.method_progress_factor,
            'prorata_computation_type': self.prorata_computation_type,
            'account_asset_id': self.account_asset_id.id,
            'account_depreciation_id': self.account_depreciation_id.id,
            'account_depreciation_expense_id': self.account_depreciation_expense_id.id,
            'journal_id': self.journal_id.id,
            'analytic_distribution': self.analytic_distribution,
        }

    @api.model
    def _create_from_move_lines(self, move_lines):
        """Assets created from the posted vendor bill lines on asset accounts."""
        assets = self.env['account.asset']
        for line in move_lines:
            account = line.account_id
            model = account.asset_model_id
            vals = {
                'name': line.name or line.move_id.name,
                'company_id': line.company_id.id,
                'original_value': line.balance,
                'acquisition_date': line.move_id.invoice_date or line.date,
                'account_asset_id': account.id,
                'original_move_line_ids': [Command.set(line.ids)],
                'model_id': model.id,
            }
            if model:
                vals.update(model._model_values())
                vals['account_asset_id'] = account.id
            asset = self.create(vals)
            asset.message_post(body=_("Asset created from %s", line.move_id._get_html_link()))
            assets |= asset
            if account.create_asset == 'validate' and model:
                asset.validate()
        return assets

    @api.model
    def _cron_post_depreciations(self):
        """Safety net next to the account auto-post cron."""
        self.search([('state', '=', 'open')])._post_due_depreciations()

    @api.ondelete(at_uninstall=False)
    def _unlink_except_posted(self):
        for asset in self:
            if asset.state in ('open', 'paused', 'close'):
                raise UserError(_("You can't delete a running or closed asset."))
            if asset.depreciation_move_ids.filtered(lambda m: m.state == 'posted'):
                raise UserError(_("You can't delete an asset with posted entries."))

    def unlink(self):
        self.depreciation_move_ids.with_context(force_delete=True).unlink()
        return super().unlink()
