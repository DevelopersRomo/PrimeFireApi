"""Background job: warn before onboarding credentials expire (licenses, certifications, permits).

Once a day, every current onboarding file whose credential expires in exactly ALERT_DAYS days gets:
- one email to the employee, per document;
- one digest per HR reviewer of that hiring country, listing every expiring document.
Alerting only on those exact days means no extra state and no daily repeats. The job runs at
ONBOARDING_EXPIRY_ALERT_HOUR_UTC, never at startup, so restarts do not resend. Emails carry the
document title and date only: no file, file name or identity data.
"""

import asyncio
import html
import logging
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import select
from sqlmodel import Session

from api.onboarding_documents import Documents, files
from api.onboarding_requirements import assignments
from bd.connection import engine as main_engine
from core.config import settings
from core.datetime_utils import utcnow
from core.license_expiry_scheduler import mail_profile_for, seconds_until_next_run
from core.ticket_sla_scheduler import database_routes
from services.notifications.email_functions import send_outlook_email
from services.notifications.notifications import generate_notification_html

logger = logging.getLogger(__name__)

ALERT_DAYS = (30, 7)


def find_expiring(db: Session, today: date) -> list[dict]:
    dates = [today + timedelta(days=days) for days in ALERT_DAYS]
    statement = (
        select(files.c.employee_id, files.c.country_id, files.c.credential_expires_on, assignments.c.title)
        .outerjoin(assignments, assignments.c.assignment_id == files.c.assignment_id)
        .where(files.c.is_current == True, files.c.purged_at.is_(None),  # noqa: E712
               files.c.credential_expires_on.in_(dates))
        .order_by(files.c.credential_expires_on, files.c.employee_id)
    )
    return [{**row, "title": row["title"] or "Signed contract"} for row in db.execute(statement).mappings()]


def _send(to_email: str, subject: str, body: str, mail_profile: str) -> bool:
    try:
        success, _id, error = asyncio.run(send_outlook_email(
            send_as_email=settings.BOT_EMAIL, to_emails=[to_email], subject=subject, body=body,
            mail_profile=mail_profile,
        ))
    except Exception:
        logger.exception("[ONBOARDING] Expiry alert email failed")
        return False
    if not success:
        logger.warning(f"[ONBOARDING] Expiry alert email failed: {error}")
    return success


def employee_body(title: str, expires_on: date, today: date, url: str) -> str:
    days = (expires_on - today).days
    return generate_notification_html(
        title="A credential in your onboarding file expires soon",
        sub_title=f"{title} · expires on {expires_on.isoformat()}",
        action_type="warning",
        message_body=(f"<p>Your <strong>{html.escape(title)}</strong> expires in {days} days "
                      f"({expires_on.isoformat()}). Upload the renewed document before that date.</p>"),
        action_url=url, action_text="Open my onboarding",
    )


def hr_body(rows: list[dict], today: date, url: str) -> str:
    def cell(value: object) -> str:
        return f'<td style="padding: 6px 10px; border-bottom: 1px solid #eee;">{html.escape(str(value))}</td>'

    body = "".join("<tr>" + cell(r["employee_name"]) + cell(r["title"]) + cell(r["credential_expires_on"].isoformat())
                   + cell((r["credential_expires_on"] - today).days) + "</tr>" for r in rows)
    head = "".join(f'<th style="padding: 6px 10px; text-align: left;">{h}</th>'
                   for h in ("Employee", "Document", "Expires on", "Days left"))
    return generate_notification_html(
        title="Onboarding credentials expiring soon",
        sub_title=f"{len(rows)} document(s) expire in the next {max(ALERT_DAYS)} days",
        action_type="warning",
        message_body=f'<table style="border-collapse: collapse; width: 100%;"><tr>{head}</tr>{body}</table>',
        action_url=url, action_text="Open onboarding",
    )


def send_expiry_alerts(db: Session, today: date, mail_profile: str) -> int:
    """Alert employees and their HR reviewers in this database. Returns emails sent."""
    rows = find_expiring(db, today)
    if not rows:
        return 0
    store, sent = Documents(db), 0
    digests: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        name, email = store.contact(row["employee_id"])
        row["employee_name"] = name
        if email:
            sent += _send(email, f"{row['title']} expires on {row['credential_expires_on'].isoformat()}",
                          employee_body(row["title"], row["credential_expires_on"], today,
                                        f"{settings.APP_URL}/workforce-management/onboarding/upload"), mail_profile)
        for reviewer in store.reviewer_emails(row["country_id"], exclude=row["employee_id"]):
            digests[reviewer].append(row)
    for reviewer, items in digests.items():
        sent += _send(reviewer, f"{len(items)} onboarding credential(s) expiring soon",
                      hr_body(items, today, f"{settings.APP_URL}/workforce-management/onboarding/review"), mail_profile)
    return sent


def run_onboarding_expiry_alerts() -> int:
    """One pass over every database. A failing database is logged and skipped."""
    today = utcnow().date()
    total = 0
    with Session(main_engine) as main_db:
        routes = [(route, engine, mail_profile_for(main_db, route)) for route, engine in database_routes(main_db)]
    for db_route, engine, mail_profile in routes:
        try:
            with Session(engine) as db:
                total += send_expiry_alerts(db, today, mail_profile)
        except Exception:
            logger.exception(f"[ONBOARDING] Expiry alerts failed for '{db_route}'")
    return total


async def run_onboarding_expiry_alert_loop() -> None:
    """Runs until cancelled (see main.lifespan)."""
    hour = settings.ONBOARDING_EXPIRY_ALERT_HOUR_UTC
    logger.info(f"Starting onboarding credential expiry alerts (daily at {hour:02d}:00 UTC)")
    while True:
        await asyncio.sleep(seconds_until_next_run(utcnow(), hour))
        try:
            sent = await asyncio.get_running_loop().run_in_executor(None, run_onboarding_expiry_alerts)
            if sent:
                logger.info(f"[ONBOARDING] Sent {sent} credential expiry email(s)")
        except Exception:
            logger.exception("[ONBOARDING] Credential expiry alert job failed")
