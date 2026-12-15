"""Employee evidence, HR review and independent jobsite clearance."""

import json
import os
from contextlib import suppress
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Integer,
    Table,
    Unicode,
    UnicodeText,
    case,
    func,
    insert,
    literal_column,
    or_,
    select,
    text,
    update,
)
from sqlmodel import Session

from api.dependencies import get_request_app_url
from api.onboarding import actor_id, contexts, metadata, require_review, require_upload, role_countries
from api.onboarding_catalog import country_settings, locked_select, trade_options
from api.onboarding_requirements import AssignmentStore, assignments, matching_scope
from bd.dependencies import get_db
from core.onboarding_file_validation import validate_onboarding_upload
from core.onboarding_secure_storage import storage_from_environment
from models.countries import Countries
from models.employees import EmployeeRoles, Employees
from models.modules import Modules, RoleModules
from services.notifications.onboarding import notify_onboarding_correction, notify_onboarding_submitted

router = APIRouter()

cases = Table(
    "onboarding_cases", metadata,
    Column("employee_id", Integer, primary_key=True), Column("country_id", Integer, primary_key=True),
    Column("stage", Unicode(16), nullable=False),
    Column("i9_choice", Unicode(16)), Column("i9_method", Unicode(20)),
    Column("i9_form_version", Unicode(40)), Column("i9_verified_at", DateTime), Column("i9_verified_by", Integer),
    Column("safety_status", Unicode(16)), Column("safety_reason", Unicode(500)),
    Column("safety_at", DateTime), Column("safety_by", Integer),
)
files = Table(
    "onboarding_files", metadata,
    Column("document_id", Integer, primary_key=True), Column("employee_id", Integer, nullable=False),
    Column("country_id", Integer, nullable=False), Column("assignment_id", Integer),
    Column("slot", Unicode(32), nullable=False), Column("version", Integer, nullable=False),
    Column("is_current", Boolean, nullable=False), Column("is_i9", Boolean, nullable=False),
    Column("legal_hold", Boolean, nullable=False), Column("file_key", Unicode(64), nullable=False),
    Column("filename", Unicode(160), nullable=False), Column("media_type", Unicode(40), nullable=False),
    Column("size_bytes", Integer, nullable=False), Column("status", Unicode(16), nullable=False),
    Column("uploaded_by", Integer, nullable=False), Column("uploaded_at", DateTime, nullable=False),
    Column("credential_expires_on", Date), Column("retain_until", DateTime, nullable=False),
    Column("review_comment", Unicode(500)), Column("reviewer_id", Integer), Column("reviewed_at", DateTime),
    Column("purged_at", DateTime),
)
events = Table(
    "onboarding_case_events", metadata,
    Column("employee_id", Integer, nullable=False), Column("country_id", Integer, nullable=False),
    Column("actor_id", Integer, nullable=False), Column("document_id", Integer),
    Column("action", Unicode(32), nullable=False), Column("details", UnicodeText),
    Column("occurred_at", DateTime),
)

Actor = Annotated[int, Depends(actor_id)]
Db = Annotated[Session, Depends(get_db)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ReviewInput(Body):
    status: Literal["in_review", "approved", "correction"]
    comment: str | None = Field(default=None, max_length=500)


class I9Choice(Body):
    choice: Literal["list_a", "list_b_and_c"]
    attested_by_hr: bool = False


class I9Verification(Body):
    method: Literal["original_documents", "dhs_alternative"]
    form_version: str = Field(min_length=1, max_length=40)


class RetentionHold(Body):
    held: bool
    reason: str = Field(min_length=1, max_length=500)


class SafetyInput(Body):
    status: Literal["pending", "cleared", "restricted"]
    reason: str = Field(min_length=1, max_length=500)


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def review_transition(previous: str, new: str, comment: str | None) -> None:
    if (previous, new) not in {("received", "in_review"), ("in_review", "approved"), ("in_review", "correction")}:
        raise HTTPException(409, "This document status transition is not allowed.")
    if new == "correction" and not (comment or "").strip():
        raise HTTPException(422, "A correction comment is required.")


def role_countries_for(actor: int, key: str, *, admin: bool = False):
    members, grants, modules = EmployeeRoles.__table__, RoleModules.__table__, Modules.__table__
    statement = (select(role_countries.c.country_id).select_from(members)
            .join(grants, grants.c.role_id == members.c.role_id)
            .join(modules, modules.c.module_id == grants.c.module_id)
            .join(role_countries, role_countries.c.role_id == members.c.role_id)
            .where(members.c.employee_id == actor, modules.c.module_key == key,
                   modules.c.is_active == True, grants.c.can_edit == True))  # noqa: E712
    return statement.where(grants.c.admin_actions == True) if admin else statement  # noqa: E712


def public_file(row):
    return {k: row[k] for k in ("document_id", "assignment_id", "slot", "version", "is_current", "filename",
            "media_type", "status", "uploaded_at", "credential_expires_on", "review_comment", "reviewed_at")}


def required_parts(rule, selected_choice, current):
    if rule["i9_evidence"]:
        return {"list_a"} if selected_choice == "list_a" else ({"list_b", "list_c"} if selected_choice == "list_b_and_c" else set())
    return {"front", "back"} if {"front", "back"}.intersection(current) else {"main"}


def is_complete(rule, choice, rows):
    current = {r["slot"]: r for r in rows if r["assignment_id"] == rule["assignment_id"] and r["is_current"]}
    expected = required_parts(rule, choice, current)
    return (bool(expected) and expected <= current.keys()), current, expected


def required_progress(store, context) -> tuple[int, int]:
    """(missing, not yet approved) required documents among the applicable file rules."""
    case = store.case(context)
    choice = case["i9_choice"] if case else None
    rows = store.current_files(context)
    missing = unapproved = 0
    for rule in store.list_assigned(context):
        if not (rule["requires_file"] and rule["is_applicable"] is True):
            continue
        done, current, expected = is_complete(rule, choice, rows)
        if not done:
            missing += 1
        elif any(current[slot]["status"] != "approved" for slot in expected):
            unapproved += 1
    return missing, unapproved


def file_scope(context):
    return (files.c.employee_id == context["employee_id"], files.c.country_id == context["country_id"])


class Documents(AssignmentStore):
    def country_code(self, context):
        return self.db.execute(select(Countries.name).where(Countries.country_id == context["country_id"])).scalar_one_or_none()

    def case(self, context):
        return self.db.execute(select(cases).where(
            cases.c.employee_id == context["employee_id"], cases.c.country_id == context["country_id"],
        )).mappings().one_or_none()

    def change_case(self, context, **values):
        employee, country = context["employee_id"], context["country_id"]
        if self.case(context) is None:
            self.db.execute(insert(cases).values(employee_id=employee, country_id=country,
                                                  **{"stage": "draft", **values}))
        else:
            self.db.execute(update(cases).where(cases.c.employee_id == employee,
                                                cases.c.country_id == country).values(**values))

    def special(self, actor, country, key):
        return self.db.execute(role_countries_for(actor, key).where(
            role_countries.c.country_id == country,
        ).limit(1)).scalar_one_or_none() is not None

    def can_read(self, context, actor):
        country = context["country_id"]
        return (self.allows(actor, country, "own_view" if actor == context["employee_id"] else "staff_view")
                or self.allows(actor, country, "review"))

    def record(self, context, actor, action, document=None, **details):
        self.db.execute(insert(events).values(
            employee_id=context["employee_id"], country_id=context["country_id"], actor_id=actor,
            document_id=document, action=action, details=json.dumps(details, default=str) if details else None,
        ))

    def contact(self, employee_id: int) -> tuple[str, str | None]:
        row = self.db.execute(select(Employees.display_name, Employees.first_name, Employees.last_name, Employees.email)
                              .where(Employees.employee_id == employee_id)).one_or_none()
        if row is None:
            return "An employee", None
        name = row.display_name or " ".join(filter(None, (row.first_name, row.last_name))) or "An employee"
        return name, row.email or None

    def reviewer_emails(self, country_id: int, exclude: int) -> list[str]:
        """Emails of everyone whose role can review onboarding in this country (same rule as `allows`)."""
        members, grants, modules, people = (EmployeeRoles.__table__, RoleModules.__table__, Modules.__table__,
                                            Employees.__table__)
        statement = (select(people.c.email).distinct().select_from(members)
                     .join(grants, grants.c.role_id == members.c.role_id)
                     .join(modules, modules.c.module_id == grants.c.module_id)
                     .join(role_countries, role_countries.c.role_id == members.c.role_id)
                     .join(people, people.c.employee_id == members.c.employee_id)
                     .where(role_countries.c.country_id == country_id, modules.c.module_key == "onboarding-review",
                            modules.c.is_active == True, grants.c.can_edit == True,  # noqa: E712
                            people.c.employee_id != exclude, people.c.email.is_not(None), people.c.email != ""))
        return list(self.db.execute(statement).scalars())

    def current_files(self, context):
        statement = select(files).where(*file_scope(context), files.c.purged_at.is_(None),
                                        or_(files.c.legal_hold == True, files.c.retain_until > now()))  # noqa: E712
        return self.db.execute(statement.order_by(files.c.document_id.desc())).mappings().all()

    def document(self, context, document_id, actor, lock=False):
        scope = (*file_scope(context), files.c.document_id == document_id,
                 files.c.purged_at.is_(None), or_(files.c.legal_hold == True, files.c.retain_until > now()))
        q = locked_select(files, *scope) if lock else select(files).where(*scope)
        row = self.db.execute(q).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Onboarding file not found.")
        i9 = row["slot"] == "i9_form"
        if row["assignment_id"] is not None:
            i9 = self.assignment(context, row["assignment_id"])["i9_evidence"]
        if i9 and actor != context["employee_id"] and not self.special(actor, context["country_id"], "onboarding-i9"):
            raise HTTPException(404, "Onboarding file not found.")
        return row

    def assignment(self, context, assignment_id):
        row = self.db.execute(select(assignments).where(
            assignments.c.assignment_id == assignment_id, assignments.c.employee_id == context["employee_id"],
            *matching_scope(assignments, context),
        )).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Onboarding assignment not found.")
        return row


def get_context(store, employee, actor, *, lock=False, read=True):
    context = store.context(employee, lock=lock)
    if context is None or (read and not store.can_read(context, actor)):
        raise HTTPException(404, "Onboarding context not found.")
    return context


def require_i9(store, context):
    if store.country_code(context) not in {"PR", "US"}:
        raise HTTPException(404, "I-9 is not configured for this hiring country.")


@router.get("/employees/{employee}/documents")
def overview(employee: int, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor)
    country = context["country_id"]
    rules = store.list_assigned(context)
    rule_map = {r["assignment_id"]: r for r in rules}
    can_i9 = store.special(actor, country, "onboarding-i9")
    can_read_i9 = employee == actor or can_i9
    case = store.case(context)
    choice = case["i9_choice"] if case else None
    rows = []
    for row in store.current_files(context):
        assignment_id = row["assignment_id"]
        if assignment_id is not None and assignment_id not in rule_map:
            continue
        i9 = row["slot"] == "i9_form" or (assignment_id is not None and rule_map[assignment_id]["i9_evidence"])
        if not i9 or can_read_i9:
            rows.append(public_file(row))
    active = [r for r in rules if r["requires_file"] and r["is_applicable"] is True and (can_read_i9 or not r["i9_evidence"])]
    completed, approved = 0, 0
    for rule in active:
        valid, current, expected = is_complete(rule, choice, rows)
        completed += valid
        approved += valid and all(current[part]["status"] == "approved" and (
            current[part]["credential_expires_on"] is None or current[part]["credential_expires_on"] >= now().date()
        ) for part in expected)
    data = dict(case) if case else {"stage": "draft"}
    if not can_read_i9:
        data = {key: value for key, value in data.items() if not key.startswith("i9_")}
    data.update(context=dict(context), rules=rules, files=rows, country_code=store.country_code(context),
                progress={"required": len(active), "uploaded": completed, "approved": approved},
                can_manage=store.allows(actor, country, "manage"), can_review=store.allows(actor, country, "review"),
                can_i9=can_i9, can_upload=store.allows(actor, country, "own_upload" if employee == actor else "staff_upload"),
                can_clear=store.special(actor, country, "onboarding-safety"), is_self=employee == actor)
    store.record(context, actor, "overview_access")
    db.commit()
    return data


@router.post("/employees/{employee}/documents", status_code=201)
def upload_document(
    employee: int, actor: Actor, db: Db, file: Annotated[UploadFile, File()],
    slot: Annotated[str, Form(pattern=r"^[a-z0-9_-]+$", max_length=32)],
    assignment_id: Annotated[int | None, Form()] = None, credential_expires_on: Annotated[date | None, Form()] = None,
):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True, read=False)
    country = context["country_id"]
    i9 = slot == "i9_form"
    if assignment_id is not None:
        require_upload(store, actor, employee, country)
        requirement = store.assignment(context, assignment_id)
        if not requirement["requires_file"] or requirement["is_applicable"] is not True:
            raise HTTPException(409, "The selected requirement does not accept a file.")
        i9 = requirement["i9_evidence"]
        if i9:
            require_i9(store, context)
            case = store.case(context)
            choice = case["i9_choice"] if case else None
            if slot not in required_parts(requirement, choice, {}):
                raise HTTPException(422, "Choose the document part from the employee's I-9 evidence lists.")
        elif slot not in {"main", "front", "back"}:
            raise HTTPException(422, "Select a document part for this requirement.")
    elif slot not in {"signed_contract", "i9_form"} or not store.allows(actor, country, "manage"):
        raise HTTPException(403, "Onboarding document upload not permitted.")
    elif slot == "i9_form":
        require_i9(store, context)

    if i9 and (employee != actor or assignment_id is None) and not store.special(actor, country, "onboarding-i9"):
        raise HTTPException(403, "I-9 evidence upload not permitted.")
    storage = storage_from_environment()
    retain_until = storage.expires(store.country_code(context), i9=i9)
    verified = validate_onboarding_upload(file)
    storage.require_clean(verified.content)
    key = storage.write(verified.content)
    prior_scope = (*file_scope(context), files.c.assignment_id == assignment_id, files.c.slot == slot)
    try:
        prior = db.execute(select(func.max(files.c.version)).where(*prior_scope)).scalar_one()
        db.execute(update(files).where(*prior_scope, files.c.is_current == True).values(is_current=False))  # noqa: E712
        values = dict(employee_id=employee, country_id=country, assignment_id=assignment_id,
                      slot=slot, version=(prior or 0) + 1, is_current=True, is_i9=i9, legal_hold=i9, file_key=key,
                      filename=verified.filename, media_type=verified.media_type, size_bytes=len(verified.content),
                      status="received", uploaded_by=actor, uploaded_at=now(), retain_until=retain_until,
                      credential_expires_on=credential_expires_on, review_comment=None, reviewed_at=None)
        store.change_case(context, stage="draft")
        document = db.execute(insert(files).values(**values).returning(files.c.document_id)).scalar_one()
        store.record(context, actor, "uploaded", document, version=values["version"])
        db.commit()
    except Exception:
        db.rollback()
        with suppress(HTTPException):
            storage.remove(key)
        raise
    return public_file({**values, "document_id": document})


@router.put("/employees/{employee}/submission/{stage}")
def submit(employee: int, stage: Literal["draft", "submitted"], actor: Actor, db: Db,
           request: Request, background_tasks: BackgroundTasks):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True, read=False)
    require_upload(store, actor, employee, context["country_id"])
    if stage == "submitted":
        missing, _unapproved = required_progress(store, context)
        if missing:
            raise HTTPException(409, f"Upload the {missing} missing required document(s) before submitting to HR review.")
    store.change_case(context, stage=stage)
    store.record(context, actor, stage)
    db.commit()
    if stage == "submitted":
        name, _email = store.contact(employee)
        code, app_url = store.country_code(context), get_request_app_url(request)
        for email in store.reviewer_emails(context["country_id"], exclude=employee):
            background_tasks.add_task(notify_onboarding_submitted, employee_name=name, country_code=code,
                                      to_email=email, app_url=app_url)
    return {"stage": stage}


@router.post("/employees/{employee}/documents/{document}/link")
def document_link(employee: int, document: int, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor)
    record = store.document(context, document, actor)
    storage = storage_from_environment()
    token = storage.issue_ticket(actor=actor, document_id=document, file_key=record["file_key"])
    store.record(context, actor, "access_link", document)
    db.commit()
    return {"path": f"/onboarding/employees/{employee}/documents/{document}/content?ticket={token}"}


@router.get("/employees/{employee}/documents/{document}/content")
def content(employee: int, document: int, ticket: Annotated[str, Query(max_length=512)], actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor)
    record = store.document(context, document, actor)
    storage = storage_from_environment()
    storage.check_ticket(ticket, actor=actor, document_id=document, file_key=record["file_key"])
    data = storage.read(record["file_key"])
    store.record(context, actor, "accessed", document)
    db.commit()
    return Response(data, media_type=record["media_type"], headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(record['filename'], safe='')}",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })


@router.put("/employees/{employee}/documents/{document}/review")
def decide_document(employee: int, document: int, body: ReviewInput, actor: Actor, db: Db,
                    request: Request, background_tasks: BackgroundTasks):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True)
    record = store.document(context, document, actor, lock=True)
    require_review(store, actor, context["country_id"], employee_id=employee, uploaded_by=record["uploaded_by"])
    case = store.case(context)
    if record["assignment_id"] is not None:
        rule = store.assignment(context, record["assignment_id"])
        if rule["is_applicable"] is not True:
            raise HTTPException(409, "This requirement is no longer applicable.")
        if rule["i9_evidence"] and record["slot"] not in required_parts(rule, case["i9_choice"] if case else None, {}):
            raise HTTPException(409, "This document does not match the current I-9 evidence lists.")
    if not record["is_current"] or not case or case["stage"] != "submitted":
        raise HTTPException(409, "Submit the current document before reviewing it.")
    review_transition(record["status"], body.status, body.comment)
    values = dict(status=body.status, review_comment=body.comment, reviewer_id=actor, reviewed_at=now())
    db.execute(update(files).where(files.c.document_id == document, *file_scope(context)).values(**values))
    store.record(context, actor, body.status, document, comment=body.comment)
    if body.status == "approved" and required_progress(store, context) == (0, 0):
        # Every required document approved: the file leaves the review queue until a new upload reopens it.
        store.change_case(context, stage="complete")
        store.record(context, actor, "complete")
    db.commit()
    if body.status == "correction":
        _name, email = store.contact(employee)
        if email:
            title = rule["title"] if record["assignment_id"] is not None else "Signed contract"
            background_tasks.add_task(notify_onboarding_correction, document_title=title, to_email=email,
                                      app_url=get_request_app_url(request))
    return public_file({**record, **values})


@router.get("/subjects")
def find_subjects(actor: Actor, db: Db, search: str = Query(default="", max_length=80),
                  department: str | None = Query(default=None, max_length=50)):
    employee = Employees.__table__
    hiring_country = func.coalesce(contexts.c.country_id, employee.c.country_id)
    staff = role_countries_for(actor, "onboarding", admin=True)
    safety = role_countries_for(actor, "onboarding-safety")
    other = or_(hiring_country.in_(staff), hiring_country.in_(safety))
    statement = select(employee.c.employee_id, employee.c.display_name, employee.c.first_name,
                       employee.c.last_name, employee.c.department, hiring_country.label("country_id"),
                       contexts.c.employee_id.label("context_employee_id"), cases.c.stage).outerjoin(
        contexts, contexts.c.employee_id == employee.c.employee_id,
    ).outerjoin(cases, (cases.c.employee_id == contexts.c.employee_id) & (cases.c.country_id == contexts.c.country_id))
    # Same scope with or without filters: the actor plus employees in their staff/safety countries.
    statement = statement.where(or_(employee.c.employee_id == actor, other))
    if search:
        statement = statement.where(or_(employee.c.display_name.contains(search, autoescape=True),
                                        employee.c.first_name.contains(search, autoescape=True),
                                        employee.c.last_name.contains(search, autoescape=True)))
    if department:
        statement = statement.where(employee.c.department == department)
    rows = db.execute(statement.order_by(done_last(), employee.c.display_name, employee.c.employee_id).limit(50)).mappings()
    return [{"employee_id": row["employee_id"], "country_id": row["country_id"], "department": row["department"],
             "has_context": row["context_employee_id"] is not None, "is_self": row["employee_id"] == actor,
             "stage": row["stage"],
             "display_name": row["display_name"] or " ".join(filter(None, (row["first_name"], row["last_name"]))) or None}
            for row in rows]


def done_last():
    return case((cases.c.stage == "complete", 1), else_=0)


@router.get("/context-options")
def context_options(actor: Actor, db: Db):
    countries = Countries.__table__
    granted = role_countries_for(actor, "onboarding", admin=True)
    allowed = select(countries.c.country_id, countries.c.name).join(
        country_settings, country_settings.c.country_id == countries.c.country_id,
    ).where(country_settings.c.is_enabled == True, countries.c.country_id.in_(granted))  # noqa: E712
    allowed_trades = select(trade_options).where(
        trade_options.c.is_enabled == True,  # noqa: E712
        trade_options.c.country_id.in_(allowed.with_only_columns(countries.c.country_id)),
    ).order_by(trade_options.c.trade, trade_options.c.subtype)
    options = db.execute(allowed_trades).mappings().all()
    return [{**row, "trades": [{"trade": item["trade"], "subtype": item["subtype"] or None} for item in options
                              if item["country_id"] == row["country_id"]]}
            for row in db.execute(allowed.order_by(countries.c.name)).mappings()]


@router.get("/dashboard")
def dashboard(actor: Actor, db: Db):
    """Employees per country and onboarding stage, with the days since the slowest one last moved."""
    countries = Countries.__table__
    last = (select(events.c.employee_id, events.c.country_id, func.max(events.c.occurred_at).label("last_at"))
            .group_by(events.c.employee_id, events.c.country_id).subquery())
    stage = func.coalesce(cases.c.stage, literal_column("'not_started'"))
    statement = (
        select(contexts.c.country_id, countries.c.name.label("country"), stage.label("stage"),
               func.count().label("employees"),
               func.max(func.datediff(text("day"), last.c.last_at, func.sysutcdatetime())).label("oldest_days"))
        .select_from(contexts)
        .join(countries, countries.c.country_id == contexts.c.country_id)
        .outerjoin(cases, (cases.c.employee_id == contexts.c.employee_id) & (cases.c.country_id == contexts.c.country_id))
        .outerjoin(last, (last.c.employee_id == contexts.c.employee_id) & (last.c.country_id == contexts.c.country_id))
        .where(contexts.c.country_id.in_(role_countries_for(actor, "onboarding-review")))
        .group_by(contexts.c.country_id, countries.c.name, stage)
        .order_by(countries.c.name, stage)
    )
    return [dict(row) for row in db.execute(statement).mappings()]


@router.get("/review-queue")
def review_queue(actor: Actor, db: Db, search: str = Query(default="", max_length=80),
                 department: str | None = Query(default=None, max_length=50),
                 offset: int = Query(default=0, ge=0)):
    employee = Employees.__table__
    # Every file in scope, so HR sees who is already done (listed last) and not only who is waiting.
    statement = (select(contexts.c.employee_id, contexts.c.country_id, employee.c.display_name, employee.c.department,
                        cases.c.stage)
                 .select_from(contexts).outerjoin(cases, (cases.c.employee_id == contexts.c.employee_id)
                                                  & (cases.c.country_id == contexts.c.country_id))
                 .join(employee, employee.c.employee_id == contexts.c.employee_id)
                 .where(contexts.c.country_id.in_(role_countries_for(actor, "onboarding-review"))))
    if search:
        statement = statement.where(or_(employee.c.display_name.contains(search, autoescape=True),
                                        employee.c.first_name.contains(search, autoescape=True),
                                        employee.c.last_name.contains(search, autoescape=True)))
    if department:
        statement = statement.where(employee.c.department == department)
    # Submitted first, then drafts, then not started (NULL sorts last descending), complete at the end.
    statement = statement.order_by(done_last(), cases.c.stage.desc(), employee.c.display_name, contexts.c.employee_id)
    return [dict(row) for row in db.execute(statement.offset(offset).limit(50)).mappings()]


@router.put("/employees/{employee}/i9/choice")
def pick_i9(employee: int, body: I9Choice, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True)
    if employee != actor:
        country = context["country_id"]
        if (not body.attested_by_hr or not store.special(actor, country, "onboarding-i9")
                or not (store.allows(actor, country, "manage") or store.allows(actor, country, "review"))):
            raise HTTPException(403, "Only the employee or authorized HR recording the employee's choice may set it.")
    require_i9(store, context)
    case = store.case(context)
    if case and case["i9_verified_at"] is not None:
        raise HTTPException(409, "The completed I-9 verification cannot be changed by the employee.")
    store.change_case(context, i9_choice=body.choice)
    store.record(context, actor, "i9_choice", choice=body.choice, attested_by_hr=employee != actor)
    db.commit()
    return body


@router.put("/employees/{employee}/i9/verification")
def verify_i9(employee: int, body: I9Verification, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True)
    country = context["country_id"]
    if (employee == actor or not store.allows(actor, country, "review")
            or not store.special(actor, country, "onboarding-i9")):
        raise HTTPException(403, "I-9 verification not permitted.")
    require_i9(store, context)
    current_form = os.environ.get("ONBOARDING_I9_CURRENT_VERSION")
    if not current_form or body.form_version != current_form:
        raise HTTPException(409, "Use the current I-9 form version configured for this environment.")
    case = store.case(context)
    if not case or case["i9_choice"] is None:
        raise HTTPException(409, "The employee must select the I-9 evidence lists first.")
    store.change_case(context, i9_method=body.method, i9_form_version=body.form_version,
                      i9_verified_at=now(), i9_verified_by=actor)
    store.record(context, actor, "i9_verified", method=body.method, form_version=body.form_version)
    db.commit()
    return body


@router.get("/employees/{employee}/safety")
def read_safety(employee: int, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor, read=False)
    if not store.special(actor, context["country_id"], "onboarding-safety"):
        raise HTTPException(404, "Site clearance not found.")
    case = store.case(context)
    return {"status": case["safety_status"] or "pending" if case else "pending", "can_clear": actor != employee}


@router.put("/employees/{employee}/safety")
def clear_site(employee: int, body: SafetyInput, actor: Actor, db: Db):
    store = Documents(db)
    context = get_context(store, employee, actor, lock=True, read=False)
    if employee == actor or not store.special(actor, context["country_id"], "onboarding-safety"):
        raise HTTPException(403, "Site clearance not permitted.")
    store.change_case(context, safety_status=body.status, safety_reason=body.reason, safety_at=now(), safety_by=actor)
    store.record(context, actor, "safety", status=body.status, reason=body.reason)
    db.commit()
    return body


@router.put("/retention/{country}/files/{document}/hold")
def set_legal_hold(country: int, document: int, payload: RetentionHold, actor: Actor, db: Db):
    store = Documents(db)
    if not store.special(actor, country, "onboarding-retention"):
        raise HTTPException(403, "Evidence retention operations not permitted.")
    scope = (files.c.country_id == country, files.c.document_id == document, files.c.purged_at.is_(None))
    row = db.execute(locked_select(files, *scope)).mappings().one_or_none()
    if row is None or (row["is_i9"] and not store.special(actor, country, "onboarding-i9")):
        raise HTTPException(404, "Onboarding file not found.")
    db.execute(update(files).where(*scope).values(legal_hold=payload.held))
    store.record(row, actor, "retention_hold", document, held=payload.held, reason=payload.reason)
    db.commit()
    return {"held": payload.held}


@router.post("/retention/{country}/purge")
def purge_expired(country: int, actor: Actor, db: Db, include_i9: bool = Query(default=False)):
    store = Documents(db)
    if not store.special(actor, country, "onboarding-retention"):
        raise HTTPException(403, "Evidence retention operations not permitted.")
    if include_i9 and not store.special(actor, country, "onboarding-i9"):
        raise HTTPException(403, "I-9 retention operations not permitted.")
    storage = storage_from_environment()
    scope = [files.c.country_id == country, files.c.retain_until <= now(), files.c.purged_at.is_(None),
             files.c.legal_hold == False]  # noqa: E712
    if not include_i9:
        scope.append(files.c.is_i9 == False)  # noqa: E712
    rows = db.execute(locked_select(files, *scope).order_by(files.c.document_id).limit(25)).mappings().all()
    for row in rows:
        storage.remove(row["file_key"])
        db.execute(update(files).where(files.c.country_id == country, files.c.document_id == row["document_id"]).values(
            purged_at=now(), filename="[removed]", review_comment=None,
        ))
        store.record(row, actor, "purged", row["document_id"])
    db.commit()
    return {"purged": len(rows)}
