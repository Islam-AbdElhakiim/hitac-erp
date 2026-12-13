# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api, models, fields
from odoo.fields import Command


HITAC_PARTNER_TYPES = [
    ('company', 'Company'),
    ('contact', 'Contact'),
    ('farm', 'Farm'),
    ('packing_house', 'Packing House'),
    ('supplier', 'Supplier'),
    ('freight_forwarder', 'Freight Forwarder'),
    ('shipping_line', 'Shipping Line'),
    ('drayage_company', 'Drayage Company'),
    ('employee', 'Employee'),
]

# hitac_type values that describe a person rather than an organisation.
HITAC_PERSON_TYPES = ('contact', 'employee')

HITAC_PRIORITIES = [
    ('A', 'A'),
    ('B', 'B'),
    ('C', 'C'),
]


class ResPartner(models.Model):
    _inherit = 'res.partner'

    hitac_type = fields.Selection(
        selection=HITAC_PARTNER_TYPES,
        string='Type',
        required=True,
        tracking=True,
    )
    whatsapp = fields.Char(string='WhatsApp')
    hitac_priority = fields.Selection(
        selection=HITAC_PRIORITIES,
        string='Priority',
        tracking=True,
    )
    hitac_verification_status = fields.Char(string='Verification Status')
    hitac_source = fields.Char(string='Source')
    hitac_source_url = fields.Char(string='Source URL')
    # Which employees may see this company (and its contacts, which follow
    # their commercial partner). Empty = every employee. Enforced by
    # security/res_partner_rules.xml; the list itself is only visible to and
    # editable by Hitac Admin (and System Admin).
    hitac_allowed_user_ids = fields.Many2many(
        'res.users',
        'hitac_partner_allowed_user_rel', 'partner_id', 'user_id',
        string='Visible To',
        domain=[('share', '=', False)],
        groups='hitac_base.group_hitac_admin,hitac_base.group_sys_admin',
        tracking=True,
        help="Employees allowed to see this company and its contacts. "
             "Leave empty to make it visible to every employee.",
    )

    @api.model
    def default_get(self, fields):
        # "Visible To" is prefilled with the signed-in user, only for those who
        # can see the field. Done here rather than with a field default: any
        # default on a group-restricted relational field, even an empty one,
        # makes create() fail for everyone else. Also skipped for OdooBot
        # (install data, crons), which would hide those partners from every
        # employee.
        res = super().default_get(fields)
        user = self.env.user
        if (
            'hitac_allowed_user_ids' in fields
            and 'hitac_allowed_user_ids' not in res
            and user.id != SUPERUSER_ID
            and (user.has_group('hitac_base.group_hitac_admin') or user.has_group('hitac_base.group_sys_admin'))
        ):
            res['hitac_allowed_user_ids'] = [Command.set(user.ids)]
        return res

    @api.onchange('hitac_type')
    def _onchange_hitac_type(self):
        for partner in self:
            partner.is_company = partner.hitac_type != 'contact'

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # A person created under a company (contact sub-form, or the
            # "Contacts/..." columns of an import) is a contact unless told otherwise.
            if not vals.get('hitac_type') and vals.get('parent_id'):
                vals['hitac_type'] = 'contact'
            self._hitac_sync_is_company(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._hitac_sync_is_company(vals)
        return super().write(vals)

    def _hitac_sync_is_company(self, vals):
        # The form keeps is_company in line with hitac_type through the onchange
        # above; imports skip onchanges, so do the same thing here for them.
        if (
            self.env.context.get('import_file')
            and vals.get('hitac_type')
            and 'is_company' not in vals
        ):
            vals['is_company'] = vals['hitac_type'] not in HITAC_PERSON_TYPES

    @api.model
    def get_import_templates(self):
        return [{
            'label': self.env._('Import Template for HITAC Companies'),
            'template': '/hitac_base/static/xls/hitac_companies_import_template.xlsx',
        }] + super().get_import_templates()
