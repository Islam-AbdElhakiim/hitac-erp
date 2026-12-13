# -*- coding: utf-8 -*-
"""Financial reports engine.

Every report is produced by ``hitac.financial.report`` from an *options*
dictionary (dates, comparison, journals, ...) and returns a generic structure::

    {
        'title': 'Balance Sheet',
        'options': {...},            # normalized options, sent back by the client
        'columns': [{'name': 'Balance', 'type': 'monetary'}, ...],
        'lines': [{
            'id': 'bs_assets',       # unique, stable id
            'parent_id': None,       # id of the parent line (for folding)
            'name': 'ASSETS',
            'level': 0,              # indentation level
            'columns': [{'value': 12.0, 'formatted': '12.00 $', 'type': 'monetary'}],
            'unfoldable': True,      # has (or can load) children
            'lazy': False,           # children must be fetched with get_expanded_lines()
            'class': 'section',      # css hint: section / total / account / detail
            'action': {...} | None,  # what to open when the line is clicked
        }, ...],
    }

The same structure feeds the OWL viewer, the PDF (QWeb) and the XLSX export.
"""
import datetime
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.tools import SQL, date_utils
from odoo.tools.misc import formatLang, format_date

# Maximum number of journal items rendered under one ledger line in the UI.
# Beyond that, a "N more items" line opens the full list of journal items.
LEDGER_LINE_LIMIT = 500

REPORTS = {
    'balance_sheet': {
        'name': 'Balance Sheet', 'date_mode': 'single', 'comparison': True,
    },
    'profit_loss': {
        'name': 'Profit and Loss', 'date_mode': 'range', 'comparison': True,
    },
    'trial_balance': {
        'name': 'Trial Balance', 'date_mode': 'range', 'comparison': False,
    },
    'general_ledger': {
        'name': 'General Ledger', 'date_mode': 'range', 'comparison': False,
    },
    'partner_ledger': {
        'name': 'Partner Ledger', 'date_mode': 'range', 'comparison': False, 'account_type_filter': True,
    },
    'aged_receivable': {
        'name': 'Aged Receivable', 'date_mode': 'single', 'comparison': False,
    },
    'aged_payable': {
        'name': 'Aged Payable', 'date_mode': 'single', 'comparison': False,
    },
    'tax_report': {
        'name': 'Tax Report', 'date_mode': 'range', 'comparison': False,
    },
}

DATE_FILTERS = [
    ('today', 'Today'),
    ('this_month', 'This Month'),
    ('this_quarter', 'This Quarter'),
    ('this_year', 'This Financial Year'),
    ('last_month', 'Last Month'),
    ('last_quarter', 'Last Quarter'),
    ('last_year', 'Last Financial Year'),
    ('custom', 'Custom'),
]

# Balance sheet structure: (key, label, children | account types, sign)
# sign = -1 for credit-natured sections so that they display positive.
BALANCE_SHEET = [
    ('assets', 'ASSETS', 1, [
        ('current_assets', 'Current Assets', 1, [
            ('bank_cash', 'Bank and Cash Accounts', 1, ['asset_cash']),
            ('receivables', 'Receivables', 1, ['asset_receivable']),
            ('other_current_assets', 'Current Assets', 1, ['asset_current']),
            ('prepayments', 'Prepayments', 1, ['asset_prepayments']),
        ]),
        ('fixed_assets', 'Plus Fixed Assets', 1, ['asset_fixed']),
        ('non_current_assets', 'Plus Non-current Assets', 1, ['asset_non_current']),
    ]),
    ('liabilities', 'LIABILITIES', -1, [
        ('current_liabilities', 'Current Liabilities', -1, [
            ('other_current_liabilities', 'Current Liabilities', -1, ['liability_current', 'liability_credit_card']),
            ('payables', 'Payables', -1, ['liability_payable']),
        ]),
        ('non_current_liabilities', 'Plus Non-current Liabilities', -1, ['liability_non_current']),
    ]),
    ('equity', 'EQUITY', -1, [
        ('unallocated_earnings', 'Unallocated Earnings', -1, [
            ('current_year_earnings', 'Current Year Unallocated Earnings', -1, 'CURRENT_YEAR_EARNINGS'),
            ('previous_years_earnings', 'Previous Years Unallocated Earnings', -1, 'PREVIOUS_YEARS_EARNINGS'),
        ]),
        ('retained_earnings', 'Retained Earnings', -1, ['equity']),
    ]),
]

PL_INCOME_TYPES = ('income', 'income_other')
PL_EXPENSE_TYPES = ('expense', 'expense_other', 'expense_depreciation', 'expense_direct_cost')
PL_TYPES = PL_INCOME_TYPES + PL_EXPENSE_TYPES

AGED_BUCKETS = [
    ('not_due', 'At Date'),
    ('1_30', '1-30'),
    ('31_60', '31-60'),
    ('61_90', '61-90'),
    ('91_120', '91-120'),
    ('older', 'Older'),
]


class HitacFinancialReport(models.AbstractModel):
    _name = 'hitac.financial.report'
    _description = 'Financial Reports Engine'

    # ------------------------------------------------------------------
    # PUBLIC API (called by the client, PDF report and XLSX controller)
    # ------------------------------------------------------------------

    @api.model
    def get_report_info(self, report_key):
        self._check_report_key(report_key)
        info = REPORTS[report_key]
        return {
            'key': report_key,
            'name': _(info['name']),
            'date_mode': info['date_mode'],
            'comparison': info['comparison'],
            'account_type_filter': info.get('account_type_filter', False),
            'date_filters': [{'key': key, 'name': _(name)} for key, name in DATE_FILTERS],
        }

    @api.model
    def get_options(self, report_key, previous_options=None):
        """Build normalized options, applying the client's previous choices."""
        self._check_report_key(report_key)
        self._check_access()
        previous = previous_options or {}
        info = REPORTS[report_key]
        today = fields.Date.context_today(self)

        date_prev = previous.get('date') or {}
        date_filter = date_prev.get('filter') or ('today' if info['date_mode'] == 'single' else 'this_year')
        if date_filter == 'custom':
            date_from = fields.Date.to_date(date_prev.get('date_from')) or today
            date_to = fields.Date.to_date(date_prev.get('date_to')) or today
            if info['date_mode'] == 'single':
                date_from = self._fiscal_year(date_to)['date_from']
        else:
            date_from, date_to = self._dates_from_filter(date_filter, today)
        if date_from > date_to:
            date_from, date_to = date_to, date_from

        comparison_prev = previous.get('comparison') or {}
        comparison = {
            'filter': comparison_prev.get('filter', 'no_comparison') if info['comparison'] else 'no_comparison',
            'number_period': max(1, min(12, int(comparison_prev.get('number_period') or 1))),
        }

        journals = self.env['account.journal'].search(
            [('company_id', 'in', self.env.companies.ids)], order='company_id, sequence, name')
        selected_journals = set(previous.get('journal_ids') or [])

        options = {
            'report_key': report_key,
            'date': {
                'mode': info['date_mode'],
                'filter': date_filter,
                'date_from': fields.Date.to_string(date_from),
                'date_to': fields.Date.to_string(date_to),
            },
            'comparison': comparison,
            'all_entries': bool(previous.get('all_entries', False)),
            'hide_zero': bool(previous.get('hide_zero', True)),
            'unfold_all': bool(previous.get('unfold_all', False)),
            'journal_ids': [j.id for j in journals if j.id in selected_journals],
            'available_journals': [{'id': j.id, 'name': j.display_name, 'code': j.code} for j in journals],
            'analytic_account_ids': [int(a) for a in previous.get('analytic_account_ids') or []],
            'account_type': previous.get('account_type') or 'both',
            'company_ids': self.env.companies.ids,
        }
        options['periods'] = self._build_periods(options)
        return options

    @api.model
    def get_report_data(self, report_key, options=None):
        options = self.get_options(report_key, options)
        handler = getattr(self, '_report_%s' % report_key)
        columns, lines = handler(options)
        if options['hide_zero']:
            lines = self._filter_zero_lines(lines)
        currency = self.env.company.currency_id
        return {
            'title': self.get_report_info(report_key)['name'],
            'company_name': ', '.join(self.env.companies.mapped('name')),
            'currency': {'symbol': currency.symbol, 'position': currency.position, 'digits': currency.decimal_places},
            'options': options,
            'columns': columns,
            'lines': lines,
            'subtitle': self._subtitle(options),
        }

    @api.model
    def get_expanded_lines(self, report_key, options, line_id):
        """Load the children of a lazy line (ledgers)."""
        options = self.get_options(report_key, options)
        expander = getattr(self, '_expand_%s' % report_key, None)
        if not expander:
            return []
        return expander(options, line_id)

    @api.model
    def get_full_report(self, report_key, options=None):
        """Report with every lazy line expanded (PDF / XLSX)."""
        data = self.get_report_data(report_key, options)
        expander = getattr(self, '_expand_%s' % report_key, None)
        if not expander:
            return data
        lines = []
        for line in data['lines']:
            lines.append(line)
            if line.get('lazy'):
                lines.extend(expander(data['options'], line['id'], limit=None))
        data['lines'] = lines
        return data

    @api.model
    def action_open_line(self, report_key, options, line_id, column_index=None):
        """Return the window action opened when the user clicks a line."""
        options = self.get_options(report_key, options)
        last_part = line_id.split('|')[-1]
        if last_part.startswith('move:'):
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'account.move',
                'res_id': int(last_part.split(':')[1]),
                'views': [[False, 'form']],
                'target': 'current',
            }
        domain = self._line_domain(report_key, options, line_id, column_index)
        if domain is None:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': _('Journal Items'),
            'res_model': 'account.move.line',
            'views': [[False, 'list'], [False, 'pivot'], [False, 'form']],
            'domain': domain,
            'context': {'search_default_group_by_account': 0, 'create': False},
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # OPTIONS HELPERS
    # ------------------------------------------------------------------

    def _check_report_key(self, report_key):
        if report_key not in REPORTS:
            raise UserError(_("Unknown report: %s", report_key))

    def _check_access(self):
        if not (self.env.user.has_group('account.group_account_readonly')
                or self.env.user.has_group('account.group_account_invoice')):
            raise UserError(_("You are not allowed to access accounting reports."))

    def _fiscal_year(self, date):
        return self.env.company.compute_fiscalyear_dates(date)

    def _dates_from_filter(self, date_filter, today):
        if date_filter == 'today':
            return self._fiscal_year(today)['date_from'], today
        if date_filter == 'this_month':
            return date_utils.start_of(today, 'month'), date_utils.end_of(today, 'month')
        if date_filter == 'last_month':
            ref = today - relativedelta(months=1)
            return date_utils.start_of(ref, 'month'), date_utils.end_of(ref, 'month')
        if date_filter == 'this_quarter':
            return date_utils.start_of(today, 'quarter'), date_utils.end_of(today, 'quarter')
        if date_filter == 'last_quarter':
            ref = today - relativedelta(months=3)
            return date_utils.start_of(ref, 'quarter'), date_utils.end_of(ref, 'quarter')
        if date_filter == 'last_year':
            fy = self._fiscal_year(self._fiscal_year(today)['date_from'] - relativedelta(days=1))
            return fy['date_from'], fy['date_to']
        # this_year (default)
        fy = self._fiscal_year(today)
        return fy['date_from'], fy['date_to']

    def _build_periods(self, options):
        """Main period first, then the comparison periods (most recent first)."""
        date_from = fields.Date.to_date(options['date']['date_from'])
        date_to = fields.Date.to_date(options['date']['date_to'])
        single = options['date']['mode'] == 'single'
        periods = [self._make_period(date_from, date_to, single)]
        comparison = options['comparison']
        if comparison['filter'] == 'no_comparison':
            return periods

        is_month_range = date_from.day == 1 and date_to == date_utils.end_of(date_to, 'month')
        for i in range(1, comparison['number_period'] + 1):
            if comparison['filter'] == 'same_last_year':
                p_from, p_to = date_from - relativedelta(years=i), date_to - relativedelta(years=i)
                if is_month_range:
                    p_to = date_utils.end_of(p_to, 'month')
            elif is_month_range:
                months = (date_to.year - date_from.year) * 12 + date_to.month - date_from.month + 1
                p_from = date_from - relativedelta(months=months * i)
                p_to = date_utils.end_of(p_from + relativedelta(months=months - 1), 'month')
            else:
                delta = (date_to - date_from).days + 1
                p_from = date_from - datetime.timedelta(days=delta * i)
                p_to = date_to - datetime.timedelta(days=delta * i)
            periods.append(self._make_period(p_from, p_to, single))
        return periods

    def _make_period(self, date_from, date_to, single):
        if single:
            name = _('As of %s', format_date(self.env, date_to))
        else:
            name = '%s - %s' % (format_date(self.env, date_from), format_date(self.env, date_to))
        return {
            'name': name,
            'date_from': fields.Date.to_string(date_from),
            'date_to': fields.Date.to_string(date_to),
        }

    def _subtitle(self, options):
        parts = [options['periods'][0]['name']]
        parts.append(_('All entries') if options['all_entries'] else _('Posted entries only'))
        if options['journal_ids']:
            codes = [j['code'] for j in options['available_journals'] if j['id'] in options['journal_ids']]
            parts.append(_('Journals: %s', ', '.join(codes)))
        return ' · '.join(parts)

    # ------------------------------------------------------------------
    # DOMAIN / QUERY HELPERS
    # ------------------------------------------------------------------

    def _base_domain(self, options):
        domain = [
            ('company_id', 'in', options['company_ids']),
            ('account_id', '!=', False),
        ]
        if options['all_entries']:
            domain.append(('parent_state', 'in', ('posted', 'draft')))
        else:
            domain.append(('parent_state', '=', 'posted'))
        if options['journal_ids']:
            domain.append(('journal_id', 'in', options['journal_ids']))
        if options['analytic_account_ids']:
            domain.append(('analytic_distribution', 'in', options['analytic_account_ids']))
        return domain

    def _date_domain(self, date_from=None, date_to=None):
        domain = []
        if date_from:
            domain.append(('date', '>=', date_from))
        if date_to:
            domain.append(('date', '<=', date_to))
        return domain

    def _sum_by_account(self, options, date_from=None, date_to=None, extra_domain=None):
        """{account: {'debit', 'credit', 'balance'}} for the given dates."""
        domain = self._base_domain(options) + self._date_domain(date_from, date_to) + (extra_domain or [])
        groups = self.env['account.move.line']._read_group(
            domain, ['account_id'], ['debit:sum', 'credit:sum', 'balance:sum'])
        return {
            account: {'debit': debit, 'credit': credit, 'balance': balance}
            for account, debit, credit, balance in groups
        }

    def _initial_balance_domain(self, date_from):
        """Lines composing the opening balance at ``date_from``.

        Balance sheet accounts carry everything before ``date_from``; P&L
        accounts only what happened since the start of the fiscal year.
        """
        fy_start = fields.Date.to_string(self._fiscal_year(fields.Date.to_date(date_from))['date_from'])
        return [
            ('date', '<', date_from),
            '|',
            ('account_id.include_initial_balance', '=', True),
            ('date', '>=', fy_start),
        ]

    def _undistributed_pl(self, options, date_from):
        """P&L of the previous fiscal years (not closed yet), at ``date_from``."""
        fy_start = self._fiscal_year(fields.Date.to_date(date_from))['date_from']
        domain = self._base_domain(options) + [
            ('date', '<', fields.Date.to_string(fy_start)),
            ('account_id.include_initial_balance', '=', False),
        ]
        groups = self.env['account.move.line']._read_group(domain, [], ['debit:sum', 'credit:sum', 'balance:sum'])
        debit, credit, balance = groups[0] if groups else (0.0, 0.0, 0.0)
        return {'debit': debit or 0.0, 'credit': credit or 0.0, 'balance': balance or 0.0}

    def _unaffected_earnings_account(self):
        return self.env['account.account'].search([
            *self.env['account.account']._check_company_domain(self.env.company),
            ('account_type', '=', 'equity_unaffected'),
        ], limit=1)

    def _line_domain(self, report_key, options, line_id, column_index=None):
        """Domain of the journal items behind a report line (drill-down)."""
        account_id = partner_id = None
        for part in line_id.split('|'):
            if part.startswith('account:'):
                account_id = int(part.split(':')[1])
            elif part.startswith('partner:'):
                value = part.split(':')[1]
                partner_id = False if value == 'none' else int(value)
            elif part.startswith('tax:'):
                tax_id = int(part.split(':')[1])
                period = options['periods'][0]
                return self._base_domain(options) + self._date_domain(period['date_from'], period['date_to']) + [
                    '|', ('tax_line_id', '=', tax_id), ('tax_ids', 'in', tax_id)]
        if account_id is None and partner_id is None:
            return None

        period_index = column_index if (column_index is not None and column_index < len(options['periods'])) else 0
        period = options['periods'][period_index if REPORTS[report_key]['comparison'] else 0]
        domain = list(self._base_domain(options))
        if account_id is not None:
            domain.append(('account_id', '=', account_id))
        if partner_id is not None:
            domain.append(('partner_id', '=', partner_id))
            if report_key == 'aged_receivable':
                domain.append(('account_id.account_type', '=', 'asset_receivable'))
            elif report_key == 'aged_payable':
                domain.append(('account_id.account_type', '=', 'liability_payable'))
            else:
                domain += self._partner_account_domain(options)
        if report_key in ('balance_sheet', 'aged_receivable', 'aged_payable'):
            domain += self._date_domain(None, period['date_to'])
            if report_key != 'balance_sheet':
                domain.append(('reconciled', '=', False))
        else:
            domain += self._date_domain(period['date_from'], period['date_to'])
        return domain

    def _make_columns_values(self, values, currency=None, types=None):
        currency = currency or self.env.company.currency_id
        result = []
        for index, value in enumerate(values):
            col_type = (types[index] if types else 'monetary')
            result.append(self._cell(value, col_type, currency))
        return result

    def _cell(self, value, col_type='monetary', currency=None):
        if col_type == 'monetary' and isinstance(value, str):
            col_type = 'string'
        if col_type == 'monetary':
            currency = currency or self.env.company.currency_id
            if value is None or value == '':
                return {'value': None, 'formatted': '', 'type': col_type}
            value = currency.round(value) + 0.0  # avoid -0.0
            return {'value': value, 'formatted': formatLang(self.env, value, currency_obj=currency), 'type': col_type}
        if col_type == 'date':
            return {
                'value': fields.Date.to_string(value) if value else None,
                'formatted': format_date(self.env, value) if value else '',
                'type': col_type,
            }
        if col_type == 'percent':
            return {'value': value, 'formatted': ('%.1f %%' % value) if value is not None else '', 'type': col_type}
        return {'value': value or '', 'formatted': value or '', 'type': 'string'}

    def _line(self, line_id, name, columns, level=0, parent_id=None, unfoldable=False,
              css='', lazy=False, clickable=False):
        return {
            'id': line_id,
            'parent_id': parent_id,
            'name': name,
            'level': level,
            'columns': columns,
            'unfoldable': unfoldable,
            'lazy': lazy,
            'class': css,
            'clickable': clickable,
        }

    def _filter_zero_lines(self, lines):
        """Drop account / partner lines whose amounts are all zero."""
        def is_zero(line):
            values = [c['value'] for c in line['columns'] if c['type'] == 'monetary']
            return values and all(not v for v in values)

        removed = set()
        result = []
        for line in lines:
            if line['parent_id'] in removed:
                removed.add(line['id'])
                continue
            if line['class'] in ('account', 'partner') and is_zero(line):
                removed.add(line['id'])
                continue
            result.append(line)
        return result

    # ------------------------------------------------------------------
    # BALANCE SHEET
    # ------------------------------------------------------------------

    def _report_balance_sheet(self, options):
        periods = options['periods']
        columns = [{'name': p['name'], 'type': 'monetary'} for p in periods]
        per_period = []
        for period in periods:
            date_to = fields.Date.to_date(period['date_to'])
            fy_start = fields.Date.to_string(self._fiscal_year(date_to)['date_from'])
            balances = self._sum_by_account(options, None, period['date_to'],
                                            [('account_id.account_type', 'not in', PL_TYPES + ('off_balance',))])
            current_pl = self._sum_by_account(options, fy_start, period['date_to'],
                                              [('account_id.account_type', 'in', PL_TYPES)])
            previous_pl = self._sum_by_account(options, None, fields.Date.to_string(
                fields.Date.to_date(fy_start) - relativedelta(days=1)),
                [('account_id.account_type', 'in', PL_TYPES)])
            unaffected = {a: v for a, v in balances.items() if a.account_type == 'equity_unaffected'}
            per_period.append({
                'balances': balances,
                'CURRENT_YEAR_EARNINGS': sum(v['balance'] for v in current_pl.values()),
                # Previous years earnings + whatever has been booked manually on
                # the "current year earnings" account (allocations).
                'PREVIOUS_YEARS_EARNINGS': sum(v['balance'] for v in previous_pl.values())
                                           + sum(v['balance'] for v in unaffected.values()),
            })

        lines = []
        totals = {}
        for node in BALANCE_SHEET:
            totals[node[0]] = self._build_tree_node(node, per_period, lines, level=0, parent_id=None,
                                                    prefix='bs')
        liab_equity = [totals['liabilities'][i] + totals['equity'][i] for i in range(len(periods))]
        lines.append(self._line('bs_total_liabilities_equity', _('LIABILITIES + EQUITY'),
                                self._make_columns_values(liab_equity), level=0, css='total'))
        return columns, lines

    def _build_tree_node(self, node, per_period, lines, level, parent_id, prefix):
        key, label, sign, content = node
        line_id = '%s_%s' % (prefix, key)
        line = self._line(line_id, _(label), [], level=level, parent_id=parent_id, unfoldable=True,
                          css='section' if level == 0 else 'group')
        lines.append(line)
        values = [0.0] * len(per_period)

        if isinstance(content, str):
            # Computed line (earnings)
            values = [sign * data[content] for data in per_period]
            line['unfoldable'] = False
        elif content and isinstance(content[0], tuple):
            for child in content:
                child_values = self._build_tree_node(child, per_period, lines, level + 1, line_id, prefix)
                # children may have a different sign than the parent (never the case today)
                child_sign = child[2]
                values = [v + c * child_sign * sign for v, c in zip(values, child_values)]
        else:
            accounts = set()
            for data in per_period:
                accounts.update(a for a in data['balances'] if a.account_type in content)
            for account in sorted(accounts, key=lambda a: (a.code or '', a.name)):
                acc_values = [sign * data['balances'].get(account, {}).get('balance', 0.0) for data in per_period]
                values = [v + a for v, a in zip(values, acc_values)]
                lines.append(self._line(
                    '%s|account:%s' % (line_id, account.id), account.display_name,
                    self._make_columns_values(acc_values), level=level + 1, parent_id=line_id,
                    css='account', clickable=True))
            line['unfoldable'] = bool(accounts)
        line['columns'] = self._make_columns_values(values)
        return values

    # ------------------------------------------------------------------
    # PROFIT AND LOSS
    # ------------------------------------------------------------------

    def _report_profit_loss(self, options):
        periods = options['periods']
        columns = [{'name': p['name'], 'type': 'monetary'} for p in periods]
        per_period = [
            self._sum_by_account(options, p['date_from'], p['date_to'],
                                 [('account_id.account_type', 'in', PL_TYPES)])
            for p in periods
        ]
        lines = []

        def section(key, label, types, sign, level=0):
            line_id = 'pl_%s' % key
            line = self._line(line_id, label, [], level=level, unfoldable=True, css='section')
            lines.append(line)
            accounts = set()
            for balances in per_period:
                accounts.update(a for a in balances if a.account_type in types)
            values = [0.0] * len(periods)
            for account in sorted(accounts, key=lambda a: (a.code or '', a.name)):
                acc_values = [sign * b.get(account, {}).get('balance', 0.0) for b in per_period]
                values = [v + a for v, a in zip(values, acc_values)]
                lines.append(self._line('%s|account:%s' % (line_id, account.id), account.display_name,
                                        self._make_columns_values(acc_values), level=level + 1,
                                        parent_id=line_id, css='account', clickable=True))
            line['unfoldable'] = bool(accounts)
            line['columns'] = self._make_columns_values(values)
            return values

        def total(key, label, values):
            lines.append(self._line('pl_%s' % key, label, self._make_columns_values(values), css='total'))
            return values

        def combine(a, b, sign=1):
            return [x + sign * y for x, y in zip(a, b)]

        revenue = section('revenue', _('Revenue'), ('income',), -1)
        cost = section('cost_of_revenue', _('Less Costs of Revenue'), ('expense_direct_cost',), 1)
        gross = total('gross_profit', _('Gross Profit'), combine(revenue, cost, -1))
        expenses = section('operating_expenses', _('Less Operating Expenses'), ('expense',), 1)
        operating = total('operating_income', _('Operating Income'), combine(gross, expenses, -1))
        other_income = section('other_income', _('Plus Other Income'), ('income_other',), -1)
        depreciation = section('depreciation', _('Less Depreciation'), ('expense_depreciation',), 1)
        other_expenses = section('other_expenses', _('Less Other Expenses'), ('expense_other',), 1)
        net = combine(combine(combine(operating, other_income), depreciation, -1), other_expenses, -1)
        total('net_profit', _('Net Profit'), net)
        return columns, lines

    # ------------------------------------------------------------------
    # TRIAL BALANCE
    # ------------------------------------------------------------------

    def _report_trial_balance(self, options):
        period = options['periods'][0]
        columns = [
            {'name': _('Initial Balance'), 'type': 'monetary'},
            {'name': _('Debit'), 'type': 'monetary'},
            {'name': _('Credit'), 'type': 'monetary'},
            {'name': _('End Balance'), 'type': 'monetary'},
        ]
        initial = self._sum_by_account(options, extra_domain=self._initial_balance_domain(period['date_from']))
        moves = self._sum_by_account(options, period['date_from'], period['date_to'])
        undistributed = self._undistributed_pl(options, period['date_from'])
        unaffected_account = self._unaffected_earnings_account()

        accounts = sorted(set(initial) | set(moves) | (set(unaffected_account) if undistributed['balance'] else set()),
                          key=lambda a: (a.code or '', a.name))
        lines = []
        totals = [0.0, 0.0, 0.0, 0.0]
        for account in accounts:
            init = initial.get(account, {}).get('balance', 0.0)
            if account == unaffected_account:
                init += undistributed['balance']
            debit = moves.get(account, {}).get('debit', 0.0)
            credit = moves.get(account, {}).get('credit', 0.0)
            values = [init, debit, credit, init + debit - credit]
            totals = [t + v for t, v in zip(totals, values)]
            lines.append(self._line('tb|account:%s' % account.id, account.display_name,
                                    self._make_columns_values(values), css='account', clickable=True))
        if undistributed['balance'] and not unaffected_account:
            values = [undistributed['balance'], 0.0, 0.0, undistributed['balance']]
            totals = [t + v for t, v in zip(totals, values)]
            lines.append(self._line('tb_undistributed', _('Undistributed Profits/Losses'),
                                    self._make_columns_values(values), css='account'))
        lines.append(self._line('tb_total', _('Total'), self._make_columns_values(totals), css='total'))
        return columns, lines

    # ------------------------------------------------------------------
    # GENERAL LEDGER
    # ------------------------------------------------------------------

    def _ledger_columns(self, with_account=False):
        columns = [
            {'name': _('Date'), 'type': 'date'},
            {'name': _('Communication'), 'type': 'string'},
            {'name': _('Partner') if not with_account else _('Account'), 'type': 'string'},
            {'name': _('Debit'), 'type': 'monetary'},
            {'name': _('Credit'), 'type': 'monetary'},
            {'name': _('Balance'), 'type': 'monetary'},
        ]
        return columns

    def _report_general_ledger(self, options):
        period = options['periods'][0]
        initial = self._sum_by_account(options, extra_domain=self._initial_balance_domain(period['date_from']))
        moves = self._sum_by_account(options, period['date_from'], period['date_to'])
        undistributed = self._undistributed_pl(options, period['date_from'])
        unaffected_account = self._unaffected_earnings_account()
        accounts = sorted(set(initial) | set(moves) | (set(unaffected_account) if undistributed['balance'] else set()),
                          key=lambda a: (a.code or '', a.name))
        lines = []
        tot_debit = tot_credit = tot_balance = 0.0
        for account in accounts:
            init = initial.get(account, {})
            init_debit, init_credit = init.get('debit', 0.0), init.get('credit', 0.0)
            if account == unaffected_account:
                init_debit += undistributed['debit']
                init_credit += undistributed['credit']
            debit = init_debit + moves.get(account, {}).get('debit', 0.0)
            credit = init_credit + moves.get(account, {}).get('credit', 0.0)
            tot_debit += debit
            tot_credit += credit
            tot_balance += debit - credit
            lines.append(self._line(
                'gl|account:%s' % account.id, account.display_name,
                [self._cell(None, 'date'), self._cell(''), self._cell(''),
                 self._cell(debit), self._cell(credit), self._cell(debit - credit)],
                unfoldable=True, lazy=True, css='account', clickable=True))
        lines.append(self._line('gl_total', _('Total'),
                                [self._cell(None, 'date'), self._cell(''), self._cell(''),
                                 self._cell(tot_debit), self._cell(tot_credit), self._cell(tot_balance)],
                                css='total'))
        return self._ledger_columns(), lines

    def _expand_general_ledger(self, options, line_id, limit=LEDGER_LINE_LIMIT):
        account_id = int(line_id.split('account:')[1])
        account = self.env['account.account'].browse(account_id)
        period = options['periods'][0]
        init_domain = self._base_domain(options) + self._initial_balance_domain(period['date_from']) + [
            ('account_id', '=', account_id)]
        groups = self.env['account.move.line']._read_group(init_domain, [], ['debit:sum', 'credit:sum'])
        init_debit, init_credit = (groups[0] if groups else (0.0, 0.0))
        init_debit, init_credit = init_debit or 0.0, init_credit or 0.0
        if account == self._unaffected_earnings_account():
            undistributed = self._undistributed_pl(options, period['date_from'])
            init_debit += undistributed['debit']
            init_credit += undistributed['credit']

        lines = [self._line('%s|initial' % line_id, _('Initial Balance'),
                            [self._cell(None, 'date'), self._cell(''), self._cell(''),
                             self._cell(init_debit), self._cell(init_credit), self._cell(init_debit - init_credit)],
                            level=1, parent_id=line_id, css='detail initial')]
        domain = self._base_domain(options) + self._date_domain(period['date_from'], period['date_to']) + [
            ('account_id', '=', account_id)]
        return lines + self._move_lines(domain, line_id, init_debit - init_credit, limit, show='partner')

    def _move_lines(self, domain, parent_id, running_balance, limit, show='partner'):
        AML = self.env['account.move.line']
        count = AML.search_count(domain) if limit else 0
        amls = AML.search(domain, order='date, move_name, id', limit=limit)
        lines = []
        for aml in amls:
            running_balance += aml.balance
            communication = ' - '.join(filter(None, [aml.move_name, aml.ref if aml.ref != aml.move_name else '',
                                                     aml.name if aml.name not in (aml.move_name, aml.ref) else '']))
            third = aml.partner_id.display_name if show == 'partner' else aml.account_id.display_name
            lines.append(self._line(
                '%s|move:%s' % (parent_id, aml.move_id.id), communication,
                [self._cell(aml.date, 'date'), self._cell(aml.journal_id.code or ''), self._cell(third or ''),
                 self._cell(aml.debit), self._cell(aml.credit), self._cell(running_balance)],
                level=1, parent_id=parent_id, css='detail', clickable=True))
        if limit and count > limit:
            lines.append(self._line(
                '%s|more' % parent_id, _('%(count)s more journal items, click on the parent line to see them all',
                                         count=count - limit),
                [self._cell(None, 'date')] + [self._cell('')] * 5, level=1, parent_id=parent_id, css='detail more'))
        return lines

    # ------------------------------------------------------------------
    # PARTNER LEDGER
    # ------------------------------------------------------------------

    def _partner_account_domain(self, options):
        account_type = options.get('account_type') or 'both'
        types = {
            'receivable': ['asset_receivable'],
            'payable': ['liability_payable'],
        }.get(account_type, ['asset_receivable', 'liability_payable'])
        return [('account_id.account_type', 'in', types)]

    def _report_partner_ledger(self, options):
        period = options['periods'][0]
        base = self._base_domain(options) + self._partner_account_domain(options)
        AML = self.env['account.move.line']
        initial = {p: (d, c) for p, d, c in AML._read_group(
            base + [('date', '<', period['date_from'])], ['partner_id'], ['debit:sum', 'credit:sum'])}
        moves = {p: (d, c) for p, d, c in AML._read_group(
            base + self._date_domain(period['date_from'], period['date_to']), ['partner_id'],
            ['debit:sum', 'credit:sum'])}
        partners = sorted(set(initial) | set(moves), key=lambda p: (not p, (p.display_name or '').lower()))
        lines = []
        tot_debit = tot_credit = 0.0
        for partner in partners:
            i_debit, i_credit = initial.get(partner, (0.0, 0.0))
            m_debit, m_credit = moves.get(partner, (0.0, 0.0))
            debit, credit = i_debit + m_debit, i_credit + m_credit
            tot_debit += debit
            tot_credit += credit
            lines.append(self._line(
                'pl|partner:%s' % (partner.id or 'none'), partner.display_name or _('Unknown Partner'),
                [self._cell(None, 'date'), self._cell(''), self._cell(''),
                 self._cell(debit), self._cell(credit), self._cell(debit - credit)],
                unfoldable=True, lazy=True, css='partner', clickable=True))
        lines.append(self._line('pl_total', _('Total'),
                                [self._cell(None, 'date'), self._cell(''), self._cell(''),
                                 self._cell(tot_debit), self._cell(tot_credit), self._cell(tot_debit - tot_credit)],
                                css='total'))
        return self._ledger_columns(with_account=True), lines

    def _expand_partner_ledger(self, options, line_id, limit=LEDGER_LINE_LIMIT):
        value = line_id.split('partner:')[1]
        partner_id = False if value == 'none' else int(value)
        period = options['periods'][0]
        base = self._base_domain(options) + self._partner_account_domain(options) + [('partner_id', '=', partner_id)]
        groups = self.env['account.move.line']._read_group(
            base + [('date', '<', period['date_from'])], [], ['debit:sum', 'credit:sum'])
        init_debit, init_credit = (groups[0] if groups else (0.0, 0.0))
        init_debit, init_credit = init_debit or 0.0, init_credit or 0.0
        lines = [self._line('%s|initial' % line_id, _('Initial Balance'),
                            [self._cell(None, 'date'), self._cell(''), self._cell(''),
                             self._cell(init_debit), self._cell(init_credit), self._cell(init_debit - init_credit)],
                            level=1, parent_id=line_id, css='detail initial')]
        domain = base + self._date_domain(period['date_from'], period['date_to'])
        return lines + self._move_lines(domain, line_id, init_debit - init_credit, limit, show='account')

    # ------------------------------------------------------------------
    # AGED RECEIVABLE / PAYABLE
    # ------------------------------------------------------------------

    def _report_aged_receivable(self, options):
        return self._aged_report(options, 'asset_receivable')

    def _report_aged_payable(self, options):
        return self._aged_report(options, 'liability_payable')

    def _aged_open_items(self, options, account_type):
        """Open items at ``date_to``: residual computed from the partials dated before it."""
        date_to = options['periods'][0]['date_to']
        domain = self._base_domain(options) + [
            ('account_id.account_type', '=', account_type),
            ('date', '<=', date_to),
        ]
        query = self.env['account.move.line']._search(domain, order='id')
        self.env.cr.execute(query.select(SQL(
            """
            account_move_line.id,
            account_move_line.balance
              - COALESCE((SELECT SUM(part.amount) FROM account_partial_reconcile part
                          WHERE part.debit_move_id = account_move_line.id AND part.max_date <= %(date)s), 0)
              + COALESCE((SELECT SUM(part.amount) FROM account_partial_reconcile part
                          WHERE part.credit_move_id = account_move_line.id AND part.max_date <= %(date)s), 0)
              AS residual
            """, date=date_to,
        )))
        currency = self.env.company.currency_id
        residuals = {aml_id: residual for aml_id, residual in self.env.cr.fetchall()
                     if not currency.is_zero(residual or 0.0)}
        return self.env['account.move.line'].browse(list(residuals)), residuals

    def _aged_bucket(self, due_date, date_to):
        days = (date_to - due_date).days
        if days <= 0:
            return 0
        for index, limit in enumerate((30, 60, 90, 120), start=1):
            if days <= limit:
                return index
        return 5

    def _aged_report(self, options, account_type):
        date_to = fields.Date.to_date(options['periods'][0]['date_to'])
        sign = 1 if account_type == 'asset_receivable' else -1
        columns = [
            {'name': _('Invoice Date'), 'type': 'date'},
            {'name': _('Due Date'), 'type': 'date'},
        ] + [{'name': _(label), 'type': 'monetary'} for _key, label in AGED_BUCKETS] + [
            {'name': _('Total'), 'type': 'monetary'}]

        amls, residuals = self._aged_open_items(options, account_type)
        by_partner = defaultdict(list)
        for aml in amls.sorted(lambda l: (l.date_maturity or l.date, l.id)):
            by_partner[aml.partner_id].append(aml)

        lines = []
        grand = [0.0] * (len(AGED_BUCKETS) + 1)
        prefix = 'ar' if sign == 1 else 'ap'
        for partner in sorted(by_partner, key=lambda p: (not p, (p.display_name or '').lower())):
            partner_line_id = '%s|partner:%s' % (prefix, partner.id or 'none')
            partner_line = self._line(partner_line_id, partner.display_name or _('Unknown Partner'), [],
                                      unfoldable=True, css='partner', clickable=True)
            lines.append(partner_line)
            totals = [0.0] * (len(AGED_BUCKETS) + 1)
            for aml in by_partner[partner]:
                amount = sign * residuals[aml.id]
                bucket = self._aged_bucket(aml.date_maturity or aml.date, date_to)
                values = [0.0] * (len(AGED_BUCKETS) + 1)
                values[bucket] = amount
                values[-1] = amount
                totals = [t + v for t, v in zip(totals, values)]
                lines.append(self._line(
                    '%s|move:%s' % (partner_line_id, aml.move_id.id), aml.move_name or aml.name,
                    [self._cell(aml.invoice_date or aml.date, 'date'), self._cell(aml.date_maturity, 'date')]
                    + [self._cell(v or None) for v in values],
                    level=1, parent_id=partner_line_id, css='detail', clickable=True))
            partner_line['columns'] = [self._cell(None, 'date'), self._cell(None, 'date')] + \
                self._make_columns_values(totals)
            grand = [g + t for g, t in zip(grand, totals)]
        lines.append(self._line('%s_total' % prefix, _('Total'),
                                [self._cell(None, 'date'), self._cell(None, 'date')] + self._make_columns_values(grand),
                                css='total'))
        return columns, lines

    # ------------------------------------------------------------------
    # TAX REPORT
    # ------------------------------------------------------------------

    def _report_tax_report(self, options):
        period = options['periods'][0]
        columns = [{'name': _('Net'), 'type': 'monetary'}, {'name': _('Tax'), 'type': 'monetary'}]
        AML = self.env['account.move.line']
        domain = self._base_domain(options) + self._date_domain(period['date_from'], period['date_to'])
        tax_amounts = dict(AML._read_group(domain + [('tax_line_id', '!=', False)], ['tax_line_id'], ['balance:sum']))
        base_amounts = dict(AML._read_group(domain + [('tax_ids', '!=', False)], ['tax_ids'], ['balance:sum']))
        taxes = set(tax_amounts) | set(base_amounts)

        lines = []
        for type_tax_use, label in (('sale', _('Sales')), ('purchase', _('Purchases')), ('none', _('Other'))):
            section_taxes = sorted((t for t in taxes if t.type_tax_use == type_tax_use),
                                   key=lambda t: (t.sequence, t.name))
            if not section_taxes:
                continue
            sign = -1 if type_tax_use == 'sale' else 1
            section_id = 'tax_%s' % type_tax_use
            section = self._line(section_id, label, [], unfoldable=True, css='section')
            lines.append(section)
            net_total = tax_total = 0.0
            for tax in section_taxes:
                net = sign * base_amounts.get(tax, 0.0)
                amount = sign * tax_amounts.get(tax, 0.0)
                net_total += net
                tax_total += amount
                lines.append(self._line('%s|tax:%s' % (section_id, tax.id), tax.display_name,
                                        self._make_columns_values([net, amount]), level=1,
                                        parent_id=section_id, css='account', clickable=True))
            section['columns'] = self._make_columns_values([net_total, tax_total])
        return columns, lines
