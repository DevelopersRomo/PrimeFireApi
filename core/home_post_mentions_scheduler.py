"""Deliver queued dashboard mentions when their posts become visible."""

import asyncio
import logging
from datetime import datetime, timedelta
from html import escape

from sqlalchemy import or_, update
from sqlmodel import Session, select

from bd.connection import engine as main_engine
from core.config import settings
from core.datetime_utils import utcnow
from core.license_expiry_scheduler import mail_profile_for
from core.ticket_sla_scheduler import database_routes
from helpers.string_helpers import validate_email
from models.employees import Employees
from models.home_posts import HomePost, HomePostMention
from services.home_posts import feed_filters, mentionable_employee_filters
from services.notifications.email_functions import send_outlook_email
from services.notifications.notifications import generate_notification_html

logger = logging.getLogger(__name__)
POLL_SECONDS = 30
RETRY_DELAY = timedelta(minutes=5)
SUBJECT = "You were mentioned in a dashboard post"


def _due_filters(db_route: str, now: datetime) -> list:
    return [
        HomePostMention.is_current,
        HomePostMention.sent_at.is_(None),
        or_(
            HomePostMention.last_attempt_at.is_(None),
            HomePostMention.last_attempt_at <= now - RETRY_DELAY,
        ),
        HomePostMention.post_id.in_(
            select(HomePost.post_id).where(HomePost.notify_mentions_by_email, *feed_filters(now))
        ),
        HomePostMention.employee_id.in_(
            select(Employees.employee_id).where(*mentionable_employee_filters(db_route))
        ),
    ]


def build_mention_email(post_title: str, author_name: str, app_url: str, post_id: int) -> str:
    base_url = app_url.rstrip("/")
    return generate_notification_html(
        title=SUBJECT,
        sub_title=escape(post_title),
        message_body=f"<p><strong>{escape(author_name)}</strong> mentioned you in a dashboard post.</p>",
        action_url=escape(f"{base_url}/dashboard?post={post_id}"),
        action_text="View post",
        app_url=escape(base_url),
    )


def deliver_post_mentions(db: Session, db_route: str, now: datetime, mail_profile: str) -> int:
    due = _due_filters(db_route, now)
    keys = db.exec(
        select(HomePostMention.post_id, HomePostMention.employee_id)
        .where(*due)
        .order_by(HomePostMention.post_id, HomePostMention.employee_id)
        .limit(50)
    ).all()
    sent = 0
    for post_id, employee_id in keys:
        # Claim this delivery before sending so parallel workers cannot both attempt it.
        claim = db.exec(
            update(HomePostMention)
            .where(HomePostMention.post_id == post_id, HomePostMention.employee_id == employee_id, *due)
            .values(last_attempt_at=now)
            .execution_options(synchronize_session=False)
        )
        if claim.rowcount != 1:
            db.rollback()
            continue

        mention = db.get(HomePostMention, (post_id, employee_id), populate_existing=True)
        post = db.get(HomePost, post_id)
        recipient = db.get(Employees, employee_id)
        email = recipient.email
        if not email or not validate_email(email):
            db.commit()
            continue
        author = db.get(Employees, mention.mentioned_by) if mention.mentioned_by else None
        name = (
            author.display_name or " ".join(filter(None, (author.first_name, author.last_name)))
            if author else ""
        )
        body = build_mention_email(post.title, name or "A colleague", mention.app_url, post_id)
        db.commit()

        try:
            success, _, _ = asyncio.run(
                send_outlook_email(
                    send_as_email=settings.BOT_EMAIL,
                    to_emails=[email],
                    subject=SUBJECT,
                    body=body,
                    mail_profile=mail_profile,
                )
            )
        except Exception:
            logger.exception("Mention delivery failed for post %s, employee %s", post_id, employee_id)
            continue
        if not success:
            logger.warning("Mention delivery failed for post %s, employee %s", post_id, employee_id)
            continue

        db.exec(
            update(HomePostMention)
            .where(HomePostMention.post_id == post_id, HomePostMention.employee_id == employee_id)
            .values(sent_at=utcnow())
            .execution_options(synchronize_session=False)
        )
        db.commit()
        sent += 1
    return sent


def run_post_mentions() -> None:
    if not settings.SEND_NOTIFICATIONS:
        return
    with Session(main_engine) as main_db:
        routes = [(route, engine, mail_profile_for(main_db, route)) for route, engine in database_routes(main_db)]
    for route, engine, mail_profile in routes:
        try:
            with Session(engine) as db:
                deliver_post_mentions(db, route, utcnow(), mail_profile)
        except Exception:
            logger.exception("Unable to process dashboard mentions for %s", route)


async def run_post_mentions_loop() -> None:
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            await asyncio.to_thread(run_post_mentions)
        except Exception:
            logger.exception("Dashboard mention job failed")
