from odoo import _, models
from odoo.exceptions import UserError

from .sale_order import HITAC_STATES, INVOICEABLE_STATES


class SaleAdvancePaymentInv(models.TransientModel):
    _inherit = 'sale.advance.payment.inv'

    def create_invoices(self):
        """Invoices may only be created from orders in Confirm or Production status.
        The form's Create Invoice button is already hidden in other states;
        this also covers the list view's Actions > Create Invoices entry,
        which opens this same wizard for any selected orders."""
        blocked = self.sale_order_ids.filtered(lambda order: order.state not in INVOICEABLE_STATES)
        if blocked:
            labels = dict(HITAC_STATES)
            raise UserError(_(
                'Invoices can only be created for orders in Confirm or Production status.\n%s',
                '\n'.join(f'{order.name}: {labels.get(order.state, order.state)}' for order in blocked),
            ))
        return super().create_invoices()
