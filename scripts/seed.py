"""Add sample data for local development. Safe to run more than once.

Run from the project root: python -m scripts.seed
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.security import hash_password
from app.db.models import Customer, Partner, Product, User
from app.db.session import get_engine
from app.domain.enums import Role

# For local sample accounts only.
SAMPLE_PASSWORD = "Password123"


def _get_or_create_user(
    session: Session, email: str, full_name: str, role: Role
) -> User:
    user = session.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(
            email=email,
            password_hash=hash_password(SAMPLE_PASSWORD),
            full_name=full_name,
            role=role,
        )
        session.add(user)
        session.flush()  # sends the INSERT now, so user.id can be used below
    return user


def _get_or_create_partner(
    session: Session, email: str, full_name: str, commission_bps: int, address: str
) -> Partner:
    user = _get_or_create_user(session, email, full_name, Role.PARTNER)
    partner = session.scalar(select(Partner).where(Partner.user_id == user.id))
    if partner is None:
        partner = Partner(user_id=user.id, commission_bps=commission_bps, address=address)
        session.add(partner)
        session.flush()
    elif partner.address == "Not provided":
        # Filled in by the migration that added addresses; give it the sample one.
        partner.address = address
    return partner


def _ensure_customer(
    session: Session, email: str, full_name: str, address: str, partner: Partner | None
) -> None:
    user = _get_or_create_user(session, email, full_name, Role.CUSTOMER)
    if session.scalar(select(Customer).where(Customer.user_id == user.id)) is None:
        session.add(
            Customer(
                user_id=user.id,
                partner_id=partner.id if partner else None,
                billing_address=address,
            )
        )


def _ensure_product(
    session: Session, name: str, price_paise: int, allows_online: bool, allows_offline: bool
) -> None:
    if session.scalar(select(Product).where(Product.name == name)) is None:
        session.add(
            Product(
                name=name,
                price_paise=price_paise,
                allows_online=allows_online,
                allows_offline=allows_offline,
            )
        )


def add_sample_data(session: Session) -> None:
    """Add whatever is missing, all in one transaction."""
    _get_or_create_user(session, "admin@example.com", "Asha Admin", Role.ADMIN)

    north_partner = _get_or_create_partner(
        session,
        "north@example.com",
        "North Resellers",
        commission_bps=1000,
        address="5 Residency Road, Bengaluru",
    )
    south_partner = _get_or_create_partner(
        session,
        "south@example.com",
        "South Resellers",
        commission_bps=725,
        address="22 Marine Drive, Kochi",
    )

    _ensure_customer(
        session, "ravi@example.com", "Ravi Kumar", "12 MG Road, Bengaluru", north_partner
    )
    _ensure_customer(
        session, "meera@example.com", "Meera Nair", "4 Beach Road, Kochi", south_partner
    )
    _ensure_customer(
        session, "direct@example.com", "Dev Direct", "9 Park Street, Kolkata", None
    )

    _ensure_product(session, "Cloud Backup 12 months", 499_900, True, True)
    _ensure_product(session, "Email Hosting 12 months", 119_900, True, False)
    _ensure_product(session, "Dedicated Server 1 month", 1_250_000, False, True)

    session.commit()


if __name__ == "__main__":
    with Session(get_engine()) as db_session:
        add_sample_data(db_session)
    print("Sample data is ready.")
