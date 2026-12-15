"""Onboarding RH notifications.

Emails carry no document contents, file names, identity numbers or review comments: they only
say that something is waiting in the app, so nothing sensitive travels by email.
"""

from services.notifications.notifications import send_custom_notification
from services.notifications.schemas import NotificationField, NotificationResponse


def _url(app_url: str | None, path: str) -> str | None:
    return f"{app_url.rstrip('/')}{path}" if app_url else None


async def notify_onboarding_submitted(
    employee_name: str, country_code: str, to_email: str, app_url: str | None = None,
) -> NotificationResponse:
    """Tell an HR reviewer that an onboarding file is waiting for validation."""
    return await send_custom_notification(
        title="Onboarding file ready for HR validation",
        sub_title=f"{employee_name} · {country_code}",
        message_body=f"{employee_name} submitted their onboarding documents. They are waiting for HR validation.",
        action_type="submitted",
        to_email=to_email,
        fields=[NotificationField(label="Employee", value=employee_name),
                NotificationField(label="Hiring country", value=country_code)],
        action_url=_url(app_url, "/workforce-management/onboarding/review"),
        action_text="Review documents",
    )


async def notify_onboarding_correction(
    document_title: str, to_email: str, app_url: str | None = None,
) -> NotificationResponse:
    """Tell the employee that HR asked for a correction; the comment stays in the app."""
    return await send_custom_notification(
        title="Your onboarding document needs a correction",
        sub_title=document_title,
        message_body=(f"HR reviewed “{document_title}” and asked for a correction. "
                      "Open your onboarding file to read the comment and upload a new version."),
        action_type="warning",
        to_email=to_email,
        fields=[NotificationField(label="Document", value=document_title)],
        action_url=_url(app_url, "/workforce-management/onboarding/upload"),
        action_text="Open my onboarding",
    )
