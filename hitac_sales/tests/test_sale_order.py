from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestSaleOrderWorkflow(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env['res.partner'].create({
            'name': 'Test Buyer',
            'hitac_type': 'company',
        })
        cls.supplier = cls.env['res.partner'].create({
            'name': 'Test Supplier',
            'hitac_type': 'supplier',
        })
        cls.product = cls.env['product.product'].create({'name': 'Test Export Product'})

    def _create_order(self, order_type):
        return self.env['sale.order'].create({
            'partner_id': self.partner.id,
            'order_type': order_type,
            'order_line': [(0, 0, {
                'product_id': self.product.id,
                'product_uom_qty': 10,
            })],
        })

    def test_local_order_skips_proforma(self):
        order = self._create_order('local')
        self.assertEqual(order.state, 'quotation')
        order.action_confirm_order()
        self.assertEqual(order.state, 'confirmed')

    def test_export_order_requires_proforma_first(self):
        order = self._create_order('export')
        with self.assertRaises(UserError):
            order.action_confirm_order()
        order.action_send_proforma()
        self.assertEqual(order.state, 'proforma')
        order.action_confirm_order()
        self.assertEqual(order.state, 'confirmed')

    def test_proforma_is_export_only(self):
        order = self._create_order('local')
        with self.assertRaises(UserError):
            order.action_send_proforma()

    def test_pi_sequence_bumps_on_each_proforma(self):
        order = self._create_order('export')
        order.action_send_proforma()
        self.assertEqual(order.pi_sequence, 1)
        order.action_reset_to_draft()
        order.action_send_proforma()
        self.assertEqual(order.pi_sequence, 2)
        self.assertTrue(order.pi_number.endswith('-02'))

    def test_supply_required_flow_needs_supply_order_linked(self):
        order = self._create_order('local')
        order.is_supply_required = True
        order.action_confirm_order()

        with self.assertRaises(UserError):
            order.action_to_production()  # must go through Supply first

        order.action_to_supply()
        self.assertEqual(order.state, 'supply')

        with self.assertRaises(UserError):
            order.action_to_production()  # no supply order linked yet

        supply_order = self.env['supply.order'].create({'supplier_id': self.supplier.id})
        order.supply_order_ids = [(4, supply_order.id)]
        order.action_to_production()
        self.assertEqual(order.state, 'production')

    def test_no_supply_required_skips_supply_stage(self):
        order = self._create_order('local')
        order.action_confirm_order()
        with self.assertRaises(UserError):
            order.action_to_supply()
        order.action_to_production()
        self.assertEqual(order.state, 'production')

    def test_full_happy_path_to_paid(self):
        order = self._create_order('local')
        order.action_confirm_order()
        order.action_to_production()
        order.action_to_shipping()
        order.action_to_departed()
        order.action_to_paid()
        self.assertEqual(order.state, 'paid')

    def test_reset_to_draft_blocked_past_confirmed(self):
        order = self._create_order('local')
        order.action_confirm_order()
        order.action_to_production()
        with self.assertRaises(UserError):
            order.action_reset_to_draft()

    def test_reset_to_supply_requires_supply_stage(self):
        order = self._create_order('local')
        order.action_confirm_order()
        order.action_to_production()
        with self.assertRaises(UserError):
            order.action_reset_to_supply()

    def test_total_carton_qty_compute(self):
        order = self._create_order('local')
        order.order_line.carton_qty = 5
        self.assertEqual(order.total_carton_qty, 5)

    # -------------------------------------------------------------------------
    # Send Quotation (export: email the customer, then Quotation -> Pro-forma)
    # -------------------------------------------------------------------------

    def test_send_quotation_emails_customer_and_moves_to_proforma(self):
        self.partner.email = 'buyer@example.com'
        order = self._create_order('export')
        order.action_send_quotation()
        self.assertEqual(order.state, 'proforma')
        self.assertEqual(order.pi_sequence, 1)
        message = order.message_ids.filtered(
            lambda m: m.subtype_id == self.env.ref('mail.mt_comment') and self.partner in m.partner_ids
        )
        self.assertEqual(len(message), 1, 'the quotation email should be posted to the customer')
        self.assertTrue(message.attachment_ids, 'the quotation document should be attached')
        self.assertIn(order.name, message.subject)

    def test_send_quotation_requires_customer_email(self):
        self.partner.email = False
        order = self._create_order('export')
        with self.assertRaises(UserError):
            order.action_send_quotation()
        self.assertEqual(order.state, 'quotation')

    def test_send_quotation_is_export_quotation_only(self):
        self.partner.email = 'buyer@example.com'
        local = self._create_order('local')
        with self.assertRaises(UserError):
            local.action_send_quotation()
        export = self._create_order('export')
        export.action_send_proforma()
        with self.assertRaises(UserError):
            export.action_send_quotation()  # already Pro-forma

    # -------------------------------------------------------------------------
    # Invoicing only from Confirmed / Production
    # -------------------------------------------------------------------------

    def _invoice_wizard(self, order):
        return self.env['sale.advance.payment.inv'].with_context(
            active_model='sale.order', active_ids=order.ids, active_id=order.id,
        ).create({'advance_payment_method': 'delivered'})

    def test_invoice_wizard_blocked_outside_confirmed_and_production(self):
        order = self._create_order('local')
        with self.assertRaisesRegex(UserError, 'Confirm or Production'):
            self._invoice_wizard(order).create_invoices()  # Quotation
        order.action_confirm_order()
        order.action_to_production()
        order.action_to_shipping()
        with self.assertRaisesRegex(UserError, 'Confirm or Production'):
            self._invoice_wizard(order).create_invoices()  # Shipping

    # -------------------------------------------------------------------------
    # Customer emails on each primary button
    # -------------------------------------------------------------------------

    def _last_customer_email(self, order):
        return order.message_ids.filtered(
            lambda m: m.subtype_id == self.env.ref('mail.mt_comment') and self.partner in m.partner_ids
        )[:1]

    def test_full_export_flow_emails_customer_at_each_step(self):
        self.partner.email = 'buyer@example.com'
        order = self._create_order('export')
        # creation and each step are separate clicks in real use: flush so the
        # chatter records every status change (Odoo skips tracking a record
        # changed in the same transaction that created it)
        self.env.flush_all()
        self.env.cr.precommit.run()
        steps = [
            ('action_send_quotation', 'proforma', 'Quotation', True),
            ('action_send_proforma_and_confirm', 'confirmed', 'Pro-forma', True),
            ('action_send_order_confirmation', 'production', 'Order Confirmation', True),
            ('action_send_shipping_notice', 'shipping', 'Production Completed', False),
            ('action_send_departed_notice', 'departed', 'Has Departed', False),
            ('action_send_paid_thanks', 'paid', 'Thank You', False),
        ]
        sent = self.env['mail.message']
        for method, state, subject_part, has_pdf in steps:
            getattr(order, method)()
            # each step is a separate click: let the chatter record the
            # status change, as the end of a real request would
            self.env.flush_all()
            self.env.cr.precommit.run()
            self.assertEqual(order.state, state, method)
            message = self._last_customer_email(order)
            self.assertNotIn(message, sent, f'{method} should post a new customer email')
            sent |= message
            self.assertIn(subject_part, message.subject, method)
            self.assertEqual(bool(message.attachment_ids), has_pdf, method)
        # the thank-you email carries the whole status history, ending with Paid
        thanks = self._last_customer_email(order)
        for label in ('Quotation', 'Pro-forma', 'Confirm', 'Production', 'Shipping', 'Departed', 'Paid'):
            self.assertIn(label, thanks.body, label)
        history = [label for label, _date in order.get_hitac_status_history()]
        self.assertEqual(history, ['Quotation', 'Pro-forma', 'Confirm', 'Production', 'Shipping', 'Departed', 'Paid'])

    def test_supply_order_production_email_sent_from_supply(self):
        self.partner.email = 'buyer@example.com'
        order = self._create_order('local')
        order.is_supply_required = True
        order.action_confirm_order()
        with self.assertRaises(UserError):
            order.action_send_order_confirmation()  # must go through Supply first
        order.action_to_supply()
        order.supply_order_ids = [(4, self.env['supply.order'].create({'supplier_id': self.supplier.id}).id)]
        order.action_send_order_confirmation()
        self.assertEqual(order.state, 'production')
        self.assertIn('Order Confirmation', self._last_customer_email(order).subject)

    def test_email_steps_require_customer_email_and_keep_state(self):
        self.partner.email = False
        order = self._create_order('local')
        order.action_confirm_order()
        with self.assertRaises(UserError):
            order.action_send_order_confirmation()
        self.assertEqual(order.state, 'confirmed')
        order.action_to_production()  # the "(no email)" path still works
        self.assertEqual(order.state, 'production')
