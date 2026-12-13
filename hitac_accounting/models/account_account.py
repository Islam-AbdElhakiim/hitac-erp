# -*- coding: utf-8 -*-
from odoo import fields, models


class AccountAccount(models.Model):
    _inherit = 'account.account'

    create_asset = fields.Selection([
        ('no', 'No'),
        ('draft', 'Create in draft'),
        ('validate', 'Create and validate'),
    ], string='Automate Assets', default='no', required=True,
        help="Create an asset automatically when a vendor bill line is posted on this account.")
    asset_model_id = fields.Many2one(
        'account.asset', string='Asset Model', company_dependent=True,
        domain="[('state', '=', 'model')]",
        help="Depreciation settings used for the assets created from this account.")
