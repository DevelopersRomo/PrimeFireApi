"""Home posts: body sanitization and the date-derived status."""

import html
from datetime import datetime, timedelta
from html.parser import HTMLParser
from itertools import batched

import nh3
from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, or_
from sqlmodel import Session, select

from models.employees import EmployeeM365Archive, Employees
from models.home_posts import HomePost, HomePostMention

STATUSES = ("draft", "scheduled", "published", "expired")

_QUILL_CLASSES = {
    "ql-align-center",
    "ql-align-right",
    "ql-align-justify",
    *(f"ql-indent-{level}" for level in range(1, 9)),
}

_CLEAN_OPTIONS = {
    "tags": {"p", "br", "strong", "b", "em", "i", "u", "s", "h1", "h2", "h3", "ul", "ol", "li", "a", "blockquote", "span"},
    "attributes": {"a": {"href"}, "li": {"data-list"}, "span": {"data-employee-id"}},
    "url_schemes": {"http", "https", "mailto"},
    "link_rel": "noopener noreferrer",
    "set_tag_attribute_values": {"a": {"target": "_blank"}},
    "allowed_classes": {**dict.fromkeys(("p", "h1", "h2", "h3", "li"), _QUILL_CLASSES), "span": {"post-mention"}},
}


class _MentionParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.employee_ids: set[int] = set()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "span":
            return
        attributes = dict(attrs)
        if "post-mention" not in (attributes.get("class") or "").split():
            return
        value = attributes.get("data-employee-id") or ""
        if 0 < len(value) <= 10 and value.isascii() and value.isdecimal() and 0 < int(value) <= 2_147_483_647:
            self.employee_ids.add(int(value))


def sanitize_body_html(raw: str) -> str:
    """Keep the Quill formatting subset; raise ValueError when no text survives."""
    cleaned = nh3.clean(raw, **_CLEAN_OPTIONS)
    if not html.unescape(nh3.clean(cleaned, tags=set())).strip():
        raise ValueError("Body must contain text")
    return cleaned


def mentionable_employee_filters(db_route: str) -> list:
    filters = [Employees.email.is_not(None), Employees.email != ""]  # noqa: PLC1901
    if db_route.lower() == "primefire":
        filters.append(Employees.employee_id.not_in(select(EmployeeM365Archive.employee_id)))
    return filters


def sync_post_mentions(db: Session, post: HomePost, author_id: int, db_route: str, app_url: str) -> None:
    parser = _MentionParser()
    parser.feed(post.body_html)
    mentions = {
        mention.employee_id: mention
        for mention in db.exec(select(HomePostMention).where(HomePostMention.post_id == post.post_id))
    }
    for employee_id, mention in mentions.items():
        if employee_id not in parser.employee_ids:
            mention.is_current = False
        elif not mention.is_current:
            mention.is_current = True
            mention.mentioned_by = author_id
            mention.app_url = app_url

    new_ids = parser.employee_ids - mentions.keys()
    # SQL Server limits the number of bind parameters per statement.
    for batch in batched(sorted(new_ids), 1000):
        valid_ids = db.exec(
            select(Employees.employee_id).where(Employees.employee_id.in_(batch), *mentionable_employee_filters(db_route))
        )
        for employee_id in valid_ids:
            db.add(HomePostMention(post_id=post.post_id, employee_id=employee_id, mentioned_by=author_id, app_url=app_url))


def post_status(post: HomePost, now: datetime) -> str:
    if post.published_at is None:
        return "draft"
    if post.published_at > now:
        return "scheduled"
    if post.expires_at is not None and post.expires_at <= now:
        return "expired"
    return "published"


def status_filter(status: str, now: datetime):
    """SQL condition matching post_status() for one status."""
    live = and_(HomePost.published_at.is_not(None), HomePost.published_at <= now)
    return {
        "draft": HomePost.published_at.is_(None),
        "scheduled": HomePost.published_at > now,
        "expired": and_(live, HomePost.expires_at <= now),
        "published": and_(live, or_(HomePost.expires_at.is_(None), HomePost.expires_at > now)),
    }[status]


def feed_filters(now: datetime) -> list:
    return [
        HomePost.is_active,
        status_filter("published", now),
        or_(
            HomePost.published_at >= now - timedelta(days=30),
            and_(HomePost.is_pinned, HomePost.published_at >= now - relativedelta(months=3)),
        ),
    ]
