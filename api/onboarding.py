"""Employee onboarding context. Identity and every query use the request tenant."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Column, Integer, MetaData, Table, Unicode, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from api.dependencies import IMPERSONATION_HEADER, get_authenticated_employee
from bd.dependencies import get_db
from models.countries import Countries
from models.employees import EmployeeRoles, Employees
from models.modules import Modules, RoleModules

router = APIRouter()

# Manual migrations only: keep these tables out of startup SQLModel.create_all.
metadata = MetaData(schema="dbo")
role_countries = Table(
    "onboarding_role_countries", metadata,
    Column("role_id", Integer, primary_key=True),
    Column("country_id", Integer, primary_key=True),
)
contexts = Table(
    "onboarding_employee_contexts", metadata,
    Column("employee_id", Integer, primary_key=True, autoincrement=False),
    Column("country_id", Integer, nullable=False),
    Column("location", Unicode(160), nullable=False),
    Column("project", Unicode(160)),
    Column("trade", Unicode(100), nullable=False),
    Column("subtype", Unicode(100)),
    Column("updated_by", Integer, nullable=False),
)

Action = Literal["own_view", "staff_view", "own_upload", "staff_upload", "manage", "review"]


class ContextInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    country_id: int = Field(gt=0)
    location: str = Field(min_length=1, max_length=160)
    project: str | None = Field(default=None, min_length=1, max_length=160)
    trade: str = Field(min_length=1, max_length=100)
    subtype: str | None = Field(default=None, min_length=1, max_length=100)


class ContextOutput(ContextInput):
    employee_id: int
    updated_by: int


class ContextStore:
    def __init__(self, db: Session):
        self.db = db

    def employee_exists(self, employee_id: int) -> bool:
        return self.db.execute(
            select(Employees.employee_id).where(Employees.employee_id == employee_id)
        ).scalar_one_or_none() is not None

    def country_exists(self, country_id: int) -> bool:
        return self.db.execute(
            select(Countries.country_id).where(Countries.country_id == country_id)
        ).scalar_one_or_none() is not None

    def has_requirements(self, employee_id: int) -> bool:
        from api.onboarding_requirements import assignments  # circular: that module imports this one

        return self.db.execute(
            select(assignments.c.assignment_id).where(assignments.c.employee_id == employee_id).limit(1)
        ).scalar_one_or_none() is not None

    def load(self, employee_id: int):
        return self.db.execute(
            select(contexts).where(contexts.c.employee_id == employee_id)
        ).mappings().one_or_none()

    def allows(self, employee_id: int, country_id: int, action: Action) -> bool:
        # Match permission and country to the same role. Merging flags first could
        # combine an HR grant from one country with a different role's scope.
        memberships = EmployeeRoles.__table__
        grants = RoleModules.__table__
        modules = Modules.__table__
        key = "onboarding-review" if action == "review" else "onboarding"
        flag = grants.c.can_edit if action in {"own_upload", "staff_upload", "manage", "review"} else grants.c.can_view
        query = (
            select(memberships.c.role_id)
            .join(grants, grants.c.role_id == memberships.c.role_id)
            .join(modules, modules.c.module_id == grants.c.module_id)
            .join(role_countries, role_countries.c.role_id == memberships.c.role_id)
            .where(
                memberships.c.employee_id == employee_id,
                role_countries.c.country_id == country_id,
                modules.c.module_key == key,
                modules.c.is_active == True,  # noqa: E712 (SQL Server bit comparison)
                flag == True,  # noqa: E712
            )
        )
        if action in {"staff_view", "staff_upload", "manage"}:
            query = query.where(grants.c.admin_actions == True)  # noqa: E712
        return self.db.execute(query.limit(1)).scalar_one_or_none() is not None

    def save(self, employee_id: int, existing, payload: ContextInput, actor_id: int):
        values = {**payload.model_dump(), "updated_by": actor_id}
        try:
            if existing is None:
                self.db.execute(insert(contexts).values(employee_id=employee_id, **values))
            else:
                # Never overwrite a context moved out of the authorized country
                # between the scope check and the write.
                result = self.db.execute(
                    update(contexts).where(
                        contexts.c.employee_id == employee_id,
                        contexts.c.country_id == existing["country_id"],
                    ).values(**values)
                )
                if result.rowcount != 1:
                    self.db.rollback()
                    raise HTTPException(409, "Onboarding context changed. Reload and try again.")
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise HTTPException(409, "Onboarding context could not be saved. Reload and try again.") from exc
        return {**values, "employee_id": employee_id}


def actor_id(request: Request, employee: Annotated[Employees, Depends(get_authenticated_employee)]) -> int:
    if IMPERSONATION_HEADER in request.headers:
        raise HTTPException(403, "Onboarding does not allow impersonation.")
    if employee.employee_id is None:
        raise HTTPException(403, "Onboarding requires an employee account.")
    return employee.employee_id


def require_upload(store: ContextStore, actor: int, employee_id: int, country_id: int) -> None:
    action = "own_upload" if actor == employee_id else "staff_upload"
    if not store.allows(actor, country_id, action):
        raise HTTPException(403, "Onboarding upload not permitted.")


def require_review(store: ContextStore, actor: int, country_id: int, *, employee_id: int, uploaded_by: int) -> None:
    if actor == uploaded_by:
        raise HTTPException(403, "You cannot approve evidence you uploaded.")
    if actor == employee_id:
        raise HTTPException(403, "You cannot approve your own onboarding evidence.")
    if not store.allows(actor, country_id, "review"):
        raise HTTPException(403, "Onboarding review not permitted.")


@router.get("/employees/{employee_id}/context", response_model=ContextOutput)
def read_context(
    employee_id: int, actor: Annotated[int, Depends(actor_id)], db: Annotated[Session, Depends(get_db)],
):
    store = ContextStore(db)
    record = store.load(employee_id)
    action = "own_view" if actor == employee_id else "staff_view"
    if record is None or not store.allows(actor, record["country_id"], action):
        raise HTTPException(404, "Onboarding context not found.")
    return dict(record)


# Separation of duties: whoever manages onboarding sets up other people's files, never their own.
SELF_SETUP = "You cannot set up your own onboarding."


@router.put("/employees/{employee_id}/context", response_model=ContextOutput)
def write_context(
    employee_id: int, payload: ContextInput,
    actor: Annotated[int, Depends(actor_id)], db: Annotated[Session, Depends(get_db)],
):
    if actor == employee_id:
        raise HTTPException(403, SELF_SETUP)
    store = ContextStore(db)
    if not store.allows(actor, payload.country_id, "manage"):
        raise HTTPException(403, "Onboarding context change not permitted.")
    existing = store.load(employee_id)
    if existing is not None and not store.allows(actor, existing["country_id"], "manage"):
        raise HTTPException(403, "Onboarding context change not permitted.")
    if not store.employee_exists(employee_id) or not store.country_exists(payload.country_id):
        raise HTTPException(404, "Employee or hiring country not found.")
    # Cases and files are kept per hiring country, so it cannot move once the catalog is applied. A new
    # trade/subtype is fine: requirements are listed by trade, so the previous trade's files stay as history.
    if (existing is not None and existing["country_id"] != payload.country_id
            and store.has_requirements(employee_id)):
        raise HTTPException(409, "The hiring country is locked once the catalog is applied.")
    return store.save(employee_id, existing, payload, actor)
