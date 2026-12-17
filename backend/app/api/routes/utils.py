from fastapi import APIRouter, Depends
from pydantic.networks import EmailStr

from app.api.deps import get_current_active_superuser
from app.core.config import settings
from app.models import Message, PublicConfig
from app.utils import generate_test_email, send_email

router = APIRouter(prefix="/utils", tags=["utils"])


@router.post(
    "/test-email/",
    dependencies=[Depends(get_current_active_superuser)],
    status_code=201,
)
def test_email(email_to: EmailStr) -> Message:
    """
    Test emails.
    """
    email_data = generate_test_email(email_to=email_to)
    send_email(
        email_to=email_to,
        subject=email_data.subject,
        html_content=email_data.html_content,
    )
    return Message(message="Test email sent")


@router.get("/config/", response_model=PublicConfig)
def public_config() -> PublicConfig:
    """Settings the login page needs before anyone is signed in."""
    return PublicConfig(open_registration=settings.USERS_OPEN_REGISTRATION)


@router.get("/health-check/")
async def health_check() -> bool:
    return True
