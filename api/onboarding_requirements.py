"""Assign version-independent rule snapshots and record HR applicability decisions."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Boolean, Column, Integer, Table, Unicode, UnicodeText, insert, or_, select, update
from sqlmodel import Session

from api.onboarding import SELF_SETUP, ContextStore, actor_id, contexts, metadata
from api.onboarding_catalog import country_settings, locked_select, requirements, trade_options
from bd.dependencies import get_db

router = APIRouter()

assignments = Table(
    "onboarding_employee_requirements", metadata,
    Column("assignment_id", Integer, primary_key=True),
    Column("employee_id", Integer, nullable=False),
    Column("country_id", Integer, nullable=False),
    Column("requirement_id", Integer, nullable=False),
    Column("trade", Unicode(100)),
    Column("subtype", Unicode(100)),
    Column("title", Unicode(160), nullable=False),
    Column("kind", Unicode(16), nullable=False),
    Column("reason", Unicode(500), nullable=False),
    Column("owner", Unicode(160), nullable=False),
    Column("requires_file", Boolean, nullable=False),
    Column("i9_evidence", Boolean, nullable=False),
    Column("is_applicable", Boolean),
    Column("decision_reason", Unicode(500)),
    Column("decided_by", Integer),
)
assignment_events = Table(
    "onboarding_requirement_events", metadata,
    Column("assignment_id", Integer, nullable=False),
    Column("actor_id", Integer, nullable=False),
    Column("action", Unicode(32), nullable=False),
    Column("before_json", UnicodeText),
    Column("after_json", UnicodeText, nullable=False),
)


class DecisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    is_applicable: bool
    reason: str = Field(min_length=1, max_length=500)


class AssignmentOutput(BaseModel):
    assignment_id: int
    requirement_id: int
    trade: str | None
    subtype: str | None
    title: str
    kind: str
    reason: str
    owner: str
    requires_file: bool
    i9_evidence: bool = False
    is_applicable: bool | None
    decision_reason: str | None


class AssignmentCount(BaseModel):
    added: int


def matching_scope(table, context):
    return (
        table.c.country_id == context["country_id"],
        or_(table.c.trade.is_(None), table.c.trade == context["trade"]),
        or_(table.c.subtype.is_(None), table.c.subtype == context["subtype"]),
    )


class AssignmentStore(ContextStore):
    def context(self, employee_id: int, lock: bool = False):
        scope = contexts.c.employee_id == employee_id
        statement = locked_select(contexts, scope) if lock else select(contexts).where(scope)
        return self.db.execute(statement).mappings().one_or_none()

    def list_assigned(self, context):
        statement = select(assignments).where(
            assignments.c.employee_id == context["employee_id"], *matching_scope(assignments, context),
        )
        return [dict(row) for row in self.db.execute(statement.order_by(assignments.c.assignment_id)).mappings()]

    def log(self, assignment_id: int, actor: int, action: str, before, after) -> None:
        self.db.execute(insert(assignment_events).values(
            assignment_id=assignment_id, actor_id=actor, action=action,
            before_json=json.dumps(before, ensure_ascii=False) if before is not None else None,
            after_json=json.dumps(after, ensure_ascii=False),
        ))

    def assign(self, context, actor: int):
        country = context["country_id"]
        enabled_country = self.db.execute(select(country_settings.c.is_enabled).where(
            country_settings.c.country_id == country,
        )).scalar_one_or_none()
        if not enabled_country:
            raise HTTPException(409, "The hiring country is not enabled for onboarding.")

        expected_options = {"", context["subtype"] or ""}
        active_options = self.db.execute(select(trade_options.c.subtype).where(
            trade_options.c.country_id == country, trade_options.c.trade == context["trade"],
            trade_options.c.subtype.in_(expected_options), trade_options.c.is_enabled == True,  # noqa: E712
        )).scalars()
        if set(active_options) != expected_options:
            raise HTTPException(409, "The assigned trade or subtype is not enabled for onboarding.")

        employee_id = context["employee_id"]
        already_assigned = select(assignments.c.requirement_id).where(
            assignments.c.employee_id == employee_id, assignments.c.country_id == country,
        )
        selection = select(requirements).where(
            *matching_scope(requirements, context), requirements.c.is_active == True,  # noqa: E712
            requirements.c.requirement_id.not_in(already_assigned),
        ).order_by(requirements.c.requirement_id)
        rules = self.db.execute(selection).mappings().all()
        for rule in rules:
            snapshot = {key: rule[key] for key in (
                "requirement_id", "trade", "subtype", "title", "kind", "reason", "owner", "requires_file", "i9_evidence",
            )}
            snapshot.update(employee_id=employee_id, country_id=country,
                            is_applicable=None if rule["kind"] == "conditional" else True)
            statement = insert(assignments).values(**snapshot).returning(assignments.c.assignment_id)
            assignment_id = self.db.execute(statement).scalar_one()
            self.log(assignment_id, actor, "assigned", None, snapshot)
        if rules:
            from api.onboarding_documents import cases  # circular: that module imports this one

            # New requirements reopen a submitted or complete file so the employee can upload them.
            self.db.execute(update(cases).where(
                cases.c.employee_id == employee_id, cases.c.country_id == country, cases.c.stage != "draft",
            ).values(stage="draft"))
            self.db.commit()
        return {"added": len(rules)}

    def decide(self, context, assignment_id: int, actor: int, payload: DecisionInput):
        scope = (assignments.c.assignment_id == assignment_id, assignments.c.employee_id == context["employee_id"],
                 *matching_scope(assignments, context))
        row = self.db.execute(locked_select(assignments, *scope)).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Onboarding assignment not found.")
        if row["kind"] != "conditional":
            raise HTTPException(422, "Only conditional requirements accept an applicability decision.")
        before = dict(row)
        if before["is_applicable"] == payload.is_applicable and before["decision_reason"] == payload.reason:
            return before
        values = {"is_applicable": payload.is_applicable, "decision_reason": payload.reason, "decided_by": actor}
        self.db.execute(update(assignments).where(*scope).values(**values))
        after = {**before, **values}
        self.log(assignment_id, actor, "applicability", before, after)
        self.db.commit()
        return after


Actor = Annotated[int, Depends(actor_id)]
Db = Annotated[Session, Depends(get_db)]


def manage_context(store: AssignmentStore, employee_id: int, actor: int):
    if actor == employee_id:
        raise HTTPException(403, SELF_SETUP)
    context = store.context(employee_id, lock=True)
    if context is None or not store.allows(actor, context["country_id"], "manage"):
        raise HTTPException(403, "Onboarding requirement change not permitted.")
    return context


@router.get("/employees/{employee_id}/requirements", response_model=list[AssignmentOutput])
def list_assignments(employee_id: int, actor: Actor, db: Db):
    store = AssignmentStore(db)
    context = store.context(employee_id)
    action = "own_view" if actor == employee_id else "staff_view"
    if context is None or not store.allows(actor, context["country_id"], action):
        raise HTTPException(404, "Onboarding context not found.")
    return store.list_assigned(context)


@router.post("/employees/{employee_id}/requirements/assign", response_model=AssignmentCount)
def assign_requirements(employee_id: int, actor: Actor, db: Db):
    store = AssignmentStore(db)
    return store.assign(manage_context(store, employee_id, actor), actor)


@router.put("/employees/{employee_id}/requirements/{assignment_id}/applicability", response_model=AssignmentOutput)
def decide_applicability(employee_id: int, assignment_id: int, payload: DecisionInput, actor: Actor, db: Db):
    if actor == employee_id:
        raise HTTPException(403, "You cannot decide your own requirement applicability.")
    store = AssignmentStore(db)
    return store.decide(manage_context(store, employee_id, actor), assignment_id, actor, payload)
