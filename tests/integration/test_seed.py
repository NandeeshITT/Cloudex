from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Customer, Partner, Product, User
from scripts.seed import seed


def count_rows(session: Session) -> list[int | None]:
    return [
        session.scalar(select(func.count()).select_from(model))
        for model in (User, Partner, Customer, Product)
    ]


def test_seed_replaces_the_migration_placeholder_address(session: Session) -> None:
    seed(session)
    north = session.scalar(
        select(Partner).join(User, User.id == Partner.user_id).where(User.email == "north@example.com")
    )
    assert north is not None
    north.address = "Not provided"  # what the migration gave existing partners
    session.commit()

    seed(session)

    assert north.address == "5 Residency Road, Bengaluru"


def test_seed_twice_adds_nothing_the_second_time(session: Session) -> None:
    seed(session)
    after_first = count_rows(session)

    seed(session)

    assert count_rows(session) == after_first == [6, 2, 3, 3]
