from typing import Any

from fastapi import APIRouter

from app.api.deps import ScopeDep, SessionDep
from app.models import (
    AthleteProfile,
    AthleteProfilePublic,
    AthleteProfileUpdate,
    get_datetime_utc,
)
from app.services.activities import recompute_all
from app.services.scope import TenantScope
from app.services.thresholds import get_profile, resolve_thresholds, zone_bands

router = APIRouter(prefix="/athlete", tags=["athlete"])


def _public(session: SessionDep, scope: TenantScope) -> dict[str, Any]:
    profile = get_profile(session, scope)
    resolved = resolve_thresholds(session, scope)
    base = (
        profile.model_dump()
        if profile
        else AthleteProfile(
            tenant_id=scope.tenant_id, user_id=scope.user_id
        ).model_dump()
    )
    return {**base, "effective": resolved.effective, **zone_bands(resolved.thresholds)}


@router.get("/profile", response_model=AthleteProfilePublic)
def read_profile(session: SessionDep, scope: ScopeDep) -> Any:
    """Athlete profile plus the effective (profile or estimated) thresholds."""
    return _public(session, scope)


@router.put("/profile", response_model=AthleteProfilePublic)
def update_profile(
    session: SessionDep, scope: ScopeDep, profile_in: AthleteProfileUpdate
) -> Any:
    """Replace the athlete profile and recompute all activity metrics."""
    profile = get_profile(session, scope)
    if profile is None:
        profile = AthleteProfile(tenant_id=scope.tenant_id, user_id=scope.user_id)
    data = profile_in.model_dump()
    if data.get("hr_zone_method") is None:
        data["hr_zone_method"] = "max_hr"
    profile.sqlmodel_update(data)
    profile.updated_at = get_datetime_utc()
    session.add(profile)
    session.commit()
    recompute_all(session, scope)
    return _public(session, scope)
