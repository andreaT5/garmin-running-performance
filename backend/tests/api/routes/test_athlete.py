import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.models import Tenant, User
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers
from tests.utils.utils import random_email, random_lower_string

API = f"{settings.API_V1_STR}/athlete/profile"


def test_profile_defaults_and_update(client: TestClient, db: Session) -> None:
    headers = new_user_headers(client=client, db=db)
    r = client.get(API, headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["effective"]["max_hr"]["source"] == "default"
    assert body["hr_zone_method"] == "max_hr"
    assert len(body["hr_zones"]) == 5
    assert body["power_zones"] == []

    activity_id = upload_tcx(client, headers, make_tcx(start=random_start()))[
        "activity_id"
    ]
    load_before = client.get(
        f"{settings.API_V1_STR}/activities/{activity_id}", headers=headers
    ).json()["training_load"]

    r = client.put(
        API,
        headers=headers,
        json={
            "max_hr": 200,
            "resting_hr": 45,
            "lthr": 180,
            "threshold_speed_mps": 4.5,
            "critical_power_w": 320,
            "hr_zone_method": "lthr",
            "sex": "female",
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["effective"]["max_hr"] == {"value": 200.0, "source": "profile"}
    assert body["effective"]["critical_power_w"]["source"] == "profile"
    assert body["hr_zones"][3]["high"] == 180
    assert len(body["power_zones"]) == 5

    # Profile change triggers re-computation of stored load
    load_after = client.get(
        f"{settings.API_V1_STR}/activities/{activity_id}", headers=headers
    ).json()["training_load"]
    assert load_after != load_before


def test_profile_validation(client: TestClient, db: Session) -> None:
    headers = new_user_headers(client=client, db=db)
    for payload in (
        {"max_hr": 150, "resting_hr": 160},
        {"max_hr": 170, "lthr": 180},
        {"hr_zone_method": "magic"},
        {"max_hr": 400},
    ):
        assert client.put(API, headers=headers, json=payload).status_code == 422


@pytest.mark.usefixtures("open_registration")
def test_signup_creates_personal_tenant(client: TestClient, db: Session) -> None:
    email = random_email()
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json={"email": email, "password": random_lower_string(), "full_name": "Ada"},
    )
    assert r.status_code == 200
    tenant_id = r.json()["tenant_id"]
    tenant = db.get(Tenant, tenant_id)
    assert tenant is not None and tenant.name == "Ada"


@pytest.mark.usefixtures("open_registration")
def test_admin_can_add_user_to_existing_tenant(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json={"email": random_email(), "password": random_lower_string()},
    )
    tenant_id = r.json()["tenant_id"]
    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json={
            "email": random_email(),
            "password": random_lower_string(),
            "tenant_id": tenant_id,
        },
    )
    assert r.status_code == 200
    assert r.json()["tenant_id"] == tenant_id
    members = db.exec(select(User).where(User.tenant_id == tenant_id)).all()
    assert len(members) == 2

    r = client.post(
        f"{settings.API_V1_STR}/users/",
        headers=superuser_token_headers,
        json={
            "email": random_email(),
            "password": random_lower_string(),
            "tenant_id": "00000000-0000-0000-0000-000000000000",
        },
    )
    assert r.status_code == 400


@pytest.mark.usefixtures("open_registration")
def test_deleting_last_user_removes_tenant(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    email, password = random_email(), random_lower_string()
    r = client.post(
        f"{settings.API_V1_STR}/users/signup",
        json={"email": email, "password": password},
    )
    user_id, tenant_id = r.json()["id"], r.json()["tenant_id"]
    r = client.delete(
        f"{settings.API_V1_STR}/users/{user_id}", headers=superuser_token_headers
    )
    assert r.status_code == 200
    db.expire_all()
    assert db.get(Tenant, tenant_id) is None
