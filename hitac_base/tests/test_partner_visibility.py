# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError
from odoo.fields import Command
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPartnerVisibility(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ali = new_test_user(cls.env, 'vis_ali', groups='base.group_user', hitac_type='employee')
        cls.mona = new_test_user(cls.env, 'vis_mona', groups='base.group_user,base.group_partner_manager', hitac_type='employee')
        cls.boss = new_test_user(cls.env, 'vis_boss', hitac_type='employee',
                                 groups='base.group_user,base.group_partner_manager,hitac_base.group_hitac_partner_see_all')
        cls.hitac_admin = new_test_user(cls.env, 'vis_hadmin', hitac_type='employee',
                                        groups='base.group_user,hitac_base.group_hitac_admin')
        Partner = cls.env['res.partner']
        cls.open_co = Partner.create({'name': 'Open Co', 'hitac_type': 'company', 'is_company': True})
        cls.secret_co = Partner.create({
            'name': 'Secret Co', 'hitac_type': 'company', 'is_company': True,
            'hitac_allowed_user_ids': [Command.set(cls.ali.ids)],
        })
        cls.secret_contact = Partner.create({
            'name': 'Secret Contact', 'hitac_type': 'contact', 'parent_id': cls.secret_co.id,
        })

    def _visible(self, user):
        return self.env['res.partner'].with_user(user).search([
            ('id', 'in', (self.open_co + self.secret_co + self.secret_contact).ids)])

    def test_allowed_user_sees_company_and_contacts(self):
        self.assertEqual(self._visible(self.ali), self.open_co + self.secret_co + self.secret_contact)

    def test_other_user_sees_only_open_companies(self):
        self.assertEqual(self._visible(self.mona), self.open_co)
        with self.assertRaises(AccessError):
            self.secret_co.with_user(self.mona).read(['name'])
        with self.assertRaises(AccessError):
            self.secret_contact.with_user(self.mona).read(['name'])

    def test_see_all_group(self):
        self.assertEqual(self._visible(self.boss), self.open_co + self.secret_co + self.secret_contact)
        self.assertTrue(self.env.ref('hitac_base.group_sys_admin').all_implied_ids
                        & self.env.ref('hitac_base.group_hitac_partner_see_all'))
        self.assertTrue(self.env.ref('hitac_base.group_hitac_admin').all_implied_ids
                        & self.env.ref('hitac_base.group_hitac_partner_see_all'))

    def test_grant_from_user_side(self):
        self.mona.with_user(self.hitac_admin).write({'hitac_visible_partner_ids': [Command.link(self.secret_co.id)]})
        self.assertIn(self.mona, self.secret_co.hitac_allowed_user_ids)
        self.assertIn(self.secret_co, self._visible(self.mona))

    def test_internal_partners_always_visible(self):
        # Employees' own partners stay readable whatever the lists say.
        self.secret_co.hitac_allowed_user_ids = [Command.set(self.ali.ids)]
        partners = (self.ali + self.boss).partner_id + self.env.company.partner_id
        self.assertEqual(partners.with_user(self.mona).read(['name']).__len__(), 3)

    def test_regular_user_cannot_edit_list(self):
        with self.assertRaises(AccessError):
            self.open_co.with_user(self.mona).write({'hitac_allowed_user_ids': [Command.set(self.mona.ids)]})

    def test_hidden_customer_name_on_documents(self):
        # A many2one pointing at a hidden company still shows its name (read with sudo).
        data = self.mona.with_user(self.mona).web_read({'parent_id': {'fields': {'display_name': {}}}})
        self.assertFalse(data[0]['parent_id'])
        self.mona.partner_id.sudo().parent_id = self.secret_co
        data = self.mona.partner_id.with_user(self.mona).web_read({'parent_id': {'fields': {'display_name': {}}}})
        self.assertEqual(data[0]['parent_id']['display_name'], 'Secret Co')

    def test_field_only_for_hitac_and_system_admin(self):
        # "See All Companies" alone sees every company but not the list itself.
        for user in (self.mona, self.boss):
            with self.assertRaises(AccessError):
                self.open_co.with_user(user).read(['hitac_allowed_user_ids'])
            arch = self.env['res.partner'].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
            self.assertNotIn('hitac_allowed_user_ids', arch)
        sys_admin = new_test_user(self.env, 'vis_sadmin', hitac_type='employee',
                                  groups='base.group_user,hitac_base.group_sys_admin')
        for user in (self.hitac_admin, sys_admin):
            self.open_co.with_user(user).read(['hitac_allowed_user_ids'])
            arch = self.env['res.partner'].with_user(user).get_views([(False, 'form')])['views']['form']['arch']
            self.assertIn('hitac_allowed_user_ids', arch)

    def test_visible_to_prefilled_with_creator(self):
        Partner = self.env['res.partner']
        self.assertEqual(Partner.with_user(self.hitac_admin).default_get(['hitac_allowed_user_ids']),
                         {'hitac_allowed_user_ids': [Command.set(self.hitac_admin.ids)]})
        company = Partner.with_user(self.hitac_admin).create({
            'name': 'Admin Co', 'hitac_type': 'company', 'is_company': True})
        self.assertEqual(company.hitac_allowed_user_ids, self.hitac_admin)
        # A list set on the form replaces the prefilled value.
        company = Partner.with_user(self.hitac_admin).create({
            'name': 'Shared Co', 'hitac_type': 'company', 'is_company': True,
            'hitac_allowed_user_ids': [Command.set((self.ali + self.mona).ids)]})
        self.assertEqual(company.hitac_allowed_user_ids, self.ali + self.mona)
        # Other employees can still create partners; nothing is prefilled for them.
        for user in (self.mona, self.boss):
            company = Partner.with_user(user).create({'name': 'Emp Co', 'hitac_type': 'company'})
            self.assertFalse(company.sudo().hitac_allowed_user_ids)
        # Nor for OdooBot (install data, crons).
        company = Partner.create({'name': 'Bot Co', 'hitac_type': 'company'})
        self.assertFalse(company.hitac_allowed_user_ids)
