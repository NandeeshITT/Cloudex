from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import Customer, Partner, Product, User
from scripts.seed import seed


def count_rows(session: Session) -> list[int | None]:
    return [
        session.scalar(select(func.count()).select_from(model))
        for model in (User, Partner, Customer, Product)
    ]


def test_seed_twice_adds_nothing_the_second_time(session: Session) -> None:
    seed(session)
    after_first = count_rows(session)

    seed(session)

    assert count_rows(session) == after_first == [6, 2, 3, 3]
