"""Who may see which orders and invoices. Decided only by the caller's token."""

from app.adapters.security import CurrentUser
from app.domain.enums import Role
from app.domain.errors import PermissionDeniedError
from app.repositories.orders import OrderScope
from app.repositories.partners import CustomerRepository, PartnerRepository


def get_order_scope(
    actor: CurrentUser, customers: CustomerRepository, partners: PartnerRepository
) -> OrderScope:
    """Admins: everything. Partners: their customers'. Customers: their own."""
    if actor.role is Role.ADMIN:
        return OrderScope()
    if actor.role is Role.PARTNER:
        partner = partners.get_partner_by_user(actor.id)
        if partner is None:
            raise PermissionDeniedError("FORBIDDEN", "No partner record for this account")
        return OrderScope(partner_id=partner.id)
    customer = customers.get_customer_by_user(actor.id)
    if customer is None:
        raise PermissionDeniedError("FORBIDDEN", "No customer record for this account")
    return OrderScope(customer_id=customer.id)
