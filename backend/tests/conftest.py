from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete

from app.ai import client as ai_client
from app.core.config import settings
from app.core.db import engine, init_db
from app.main import app
from app.models import Tenant, User
from tests.utils.user import authentication_token_from_email
from tests.utils.utils import get_superuser_token_headers


@pytest.fixture(scope="session", autouse=True)
def db() -> Generator[Session]:
    with Session(engine) as session:
        init_db(session)
        yield session
        # Domain rows (activities, goals, ...) cascade from users and tenants
        statement = delete(User)
        session.execute(statement)
        statement = delete(Tenant)
        session.execute(statement)
        session.commit()


@pytest.fixture(autouse=True)
def _reset_ai_capabilities() -> Generator[None]:
    """Optional AI request features a fake provider rejected stay per test."""
    ai_client._unsupported.clear()
    yield
    ai_client._unsupported.clear()


@pytest.fixture
def open_registration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Self sign-up is closed by default; some tests need it open."""
    monkeypatch.setattr(settings, "USERS_OPEN_REGISTRATION", True)


@pytest.fixture(scope="module")
def client() -> Generator[TestClient]:
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def superuser_token_headers(client: TestClient) -> dict[str, str]:
    return get_superuser_token_headers(client)


@pytest.fixture(scope="module")
def normal_user_token_headers(client: TestClient, db: Session) -> dict[str, str]:
    return authentication_token_from_email(
        client=client, email=settings.EMAIL_TEST_USER, db=db
    )
