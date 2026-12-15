"""Country-scoped catalog rules and their change history."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import Boolean, Column, Integer, Table, Unicode, UnicodeText, delete, func, insert, select, update
from sqlmodel import Session

from api.dependencies import require_module_permission
from api.onboarding import ContextStore, actor_id, metadata, role_countries
from bd.dependencies import get_db
from models.countries import Countries
from models.employees import EmployeeRoles, Roles
from models.modules import Modules, RoleModules

router = APIRouter(prefix="/catalog")

requirements = Table(
    "onboarding_catalog_requirements", metadata,
    Column("requirement_id", Integer, primary_key=True),
    Column("country_id", Integer, nullable=False),
    Column("trade", Unicode(100)),
    Column("subtype", Unicode(100)),
    Column("title", Unicode(160), nullable=False),
    Column("kind", Unicode(16), nullable=False),
    Column("reason", Unicode(500), nullable=False),
    Column("owner", Unicode(160), nullable=False),
    Column("requires_file", Boolean, nullable=False),
    Column("i9_evidence", Boolean, nullable=False),
    Column("is_active", Boolean, nullable=False),
    Column("sources", Unicode(1000)),
)
country_settings = Table(
    "onboarding_catalog_countries", metadata,
    Column("country_id", Integer, primary_key=True, autoincrement=False),
    Column("is_enabled", Boolean, nullable=False),
)
trade_options = Table(
    "onboarding_catalog_trades", metadata,
    Column("country_id", Integer, primary_key=True),
    Column("trade", Unicode(100), primary_key=True),
    Column("subtype", Unicode(100), primary_key=True),
    Column("is_enabled", Boolean, nullable=False),
)
changes = Table(
    "onboarding_catalog_changes", metadata,
    Column("country_id", Integer, nullable=False),
    Column("entity_type", Unicode(32), nullable=False),
    Column("entity_key", Unicode(512), nullable=False),
    Column("actor_id", Integer, nullable=False),
    Column("before_json", UnicodeText),
    Column("after_json", UnicodeText, nullable=False),
)


# Hiring countries onboarding supports, by their dbo.countries code.
JURISDICTIONS = ("DO", "MX", "PR", "US")


class RequirementInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    trade: str | None = Field(default=None, min_length=1, max_length=100)
    subtype: str | None = Field(default=None, min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=160)
    kind: Literal["base", "policy", "conditional", "data", "hr_task"]
    reason: str = Field(min_length=1, max_length=500)
    owner: str = Field(min_length=1, max_length=160)
    requires_file: bool
    i9_evidence: bool = False
    is_active: bool = False
    # Legal/official sources, one per line: "[n] Title — URL".
    sources: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_rule(self):
        if self.subtype and not self.trade:
            raise ValueError("A subtype requires a trade.")
        if self.requires_file and self.kind in {"data", "hr_task"}:
            raise ValueError("Data and HR tasks cannot require an employee upload.")
        if self.i9_evidence and (self.kind != "conditional" or not self.requires_file):
            raise ValueError("I-9 evidence must be a conditional file requirement.")
        return self


class RequirementOutput(RequirementInput):
    requirement_id: int
    country_id: int


class CountryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    is_enabled: bool


class CountrySetting(CountryInput):
    country_id: int


class CountryOption(CountrySetting):
    name: str | None


class TradeOption(CountryInput):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    trade: str = Field(min_length=1, max_length=100)
    subtype: str | None = Field(default=None, min_length=1, max_length=100)


def locked_select(table, *scope):
    return select(table).where(*scope).with_hint(table, "WITH (UPDLOCK, HOLDLOCK)", dialect_name="mssql")


class CatalogStore(ContextStore):
    def scope(self, employee_id: int, action: str):
        roles = EmployeeRoles.__table__
        grants = RoleModules.__table__
        modules = Modules.__table__
        flag = {"catalog_read": grants.c.can_view, "catalog_edit": grants.c.can_edit}[action]
        return (
            select(role_countries.c.country_id)
            .select_from(roles)
            .join(grants, grants.c.role_id == roles.c.role_id)
            .join(modules, modules.c.module_id == grants.c.module_id)
            .join(role_countries, role_countries.c.role_id == roles.c.role_id)
            .where(
                roles.c.employee_id == employee_id,
                modules.c.module_key == "onboarding-catalog",
                modules.c.is_active == True,  # noqa: E712 (SQL Server bit comparison)
                flag == True,  # noqa: E712
            )
        )

    def allows(self, employee_id: int, country_id: int, action: str) -> bool:
        statement = self.scope(employee_id, action).where(role_countries.c.country_id == country_id).limit(1)
        return self.db.execute(statement).scalar_one_or_none() is not None

    def countries(self, actor: int):
        countries = Countries.__table__
        stmt = (
            select(countries.c.country_id, countries.c.name, country_settings.c.is_enabled)
            .outerjoin(country_settings, countries.c.country_id == country_settings.c.country_id)
            .where(countries.c.country_id.in_(self.scope(actor, "catalog_read")))
            .order_by(countries.c.name, countries.c.country_id)
        )
        return [{**row, "is_enabled": bool(row["is_enabled"])} for row in self.db.execute(stmt).mappings()]

    def set_country(self, country_id: int, actor: int, enabled: bool):
        if not self.country_exists(country_id):
            raise HTTPException(404, "Hiring country not found.")
        scope = country_settings.c.country_id == country_id
        row = self.db.execute(locked_select(country_settings, scope)).mappings().one_or_none()
        before = dict(row) if row is not None else None
        after = {"country_id": country_id, "is_enabled": enabled}
        if before != after:
            stmt = insert(country_settings) if row is None else update(country_settings).where(scope)
            self.db.execute(stmt.values(**after))
            self.audit(country_id, actor, "country", str(country_id), before, after)
            self.db.commit()
        return after

    def trades(self, country_id: int):
        stmt = select(trade_options).where(trade_options.c.country_id == country_id)
        return [
            TradeOption(trade=row["trade"], subtype=row["subtype"] or None, is_enabled=row["is_enabled"])
            for row in self.db.execute(stmt.order_by(trade_options.c.trade, trade_options.c.subtype)).mappings()
        ]

    def trade_exists(self, country_id: int, trade: str, subtype: str | None = None) -> bool:
        stmt = select(trade_options.c.trade).where(
            trade_options.c.country_id == country_id, trade_options.c.trade == trade,
            trade_options.c.subtype == (subtype or ""),
        )
        return self.db.execute(stmt).scalar_one_or_none() is not None

    def set_trade(self, country_id: int, actor: int, payload: TradeOption):
        if not self.country_exists(country_id):
            raise HTTPException(404, "Hiring country not found.")
        if payload.subtype and not self.trade_exists(country_id, payload.trade):
            raise HTTPException(422, "Register the parent trade before adding a subtype.")
        values = {**payload.model_dump(), "country_id": country_id, "subtype": payload.subtype or ""}
        scope = (trade_options.c.country_id == country_id, trade_options.c.trade == payload.trade,
                 trade_options.c.subtype == values["subtype"])
        row = self.db.execute(locked_select(trade_options, *scope)).mappings().one_or_none()
        before = dict(row) if row is not None else None
        if before != values:
            stmt = insert(trade_options) if row is None else update(trade_options).where(*scope)
            self.db.execute(stmt.values(**values))
            key = json.dumps([payload.trade, payload.subtype], ensure_ascii=False, separators=(",", ":"))
            self.audit(country_id, actor, "trade", key, before, values)
            self.db.commit()
        return payload

    def validate_trade(self, country_id: int, payload: RequirementInput) -> None:
        if payload.i9_evidence:
            code = self.db.execute(select(Countries.name).where(Countries.country_id == country_id)).scalar_one_or_none()
            if code not in {"US", "PR"}:
                raise HTTPException(422, "I-9 evidence is only available for US and PR.")
        if payload.trade and not self.trade_exists(country_id, payload.trade, payload.subtype):
            raise HTTPException(422, "Register the trade or subtype before assigning a requirement.")

    def list(self, country_id: int):
        stmt = select(requirements).where(requirements.c.country_id == country_id)
        return [dict(row) for row in self.db.execute(stmt.order_by(requirements.c.requirement_id)).mappings()]

    def access(self):
        roles, countries = Roles.__table__, Countries.__table__
        return {
            "roles": [dict(r) for r in self.db.execute(
                select(roles.c.role_id, roles.c.role_name).order_by(roles.c.role_name)).mappings()],
            "countries": [dict(r) for r in self.db.execute(
                select(countries.c.country_id, countries.c.name).where(countries.c.name.in_(JURISDICTIONS))
                .order_by(countries.c.name)).mappings()],
            "grants": [[r["role_id"], r["country_id"]] for r in self.db.execute(select(role_countries)).mappings()],
        }

    def set_access(self, role_id: int, country_id: int, granted: bool, actor: int) -> None:
        if not self.country_exists(country_id):
            raise HTTPException(404, "Hiring country not found.")
        if self.db.execute(select(Roles.role_id).where(Roles.role_id == role_id)).scalar_one_or_none() is None:
            raise HTTPException(404, "Role not found.")
        scope = (role_countries.c.role_id == role_id, role_countries.c.country_id == country_id)
        exists = self.db.execute(select(role_countries.c.role_id).where(*scope)).scalar_one_or_none() is not None
        if exists != granted:
            self.db.execute(insert(role_countries).values(role_id=role_id, country_id=country_id) if granted
                            else delete(role_countries).where(*scope))
            self.audit(country_id, actor, "access", str(role_id), {"granted": exists}, {"granted": granted})
            self.db.commit()

    def audit(self, country_id: int, actor: int, entity_type: str, entity_key: str, before, after) -> None:
        self.db.execute(insert(changes).values(
            country_id=country_id, actor_id=actor, entity_type=entity_type, entity_key=entity_key,
            before_json=json.dumps(before, ensure_ascii=False) if before is not None else None,
            after_json=json.dumps(after, ensure_ascii=False),
        ))

    def create(self, country_id: int, actor: int, payload: RequirementInput):
        if not self.country_exists(country_id):
            raise HTTPException(404, "Hiring country not found.")
        self.validate_trade(country_id, payload)
        values = {**payload.model_dump(), "country_id": country_id}
        created = self.db.execute(insert(requirements).values(**values).returning(requirements.c.requirement_id))
        record = {**values, "requirement_id": created.scalar_one()}
        self.audit(country_id, actor, "requirement", str(record["requirement_id"]), None, record)
        self.db.commit()
        return record

    def change(self, country_id: int, requirement_id: int, actor: int, payload: RequirementInput | None):
        scope = (requirements.c.country_id == country_id, requirements.c.requirement_id == requirement_id)
        row = self.db.execute(locked_select(requirements, *scope)).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Onboarding requirement not found.")
        before = dict(row)
        if payload is not None:
            self.validate_trade(country_id, payload)
        values = payload.model_dump() if payload is not None else {"is_active": False}
        after = {**before, **values}
        if before != after:
            self.db.execute(update(requirements).where(*scope).values(**values))
            self.audit(country_id, actor, "requirement", str(requirement_id), before, after)
            self.db.commit()
        return after

    def delete(self, country_id: int, requirement_id: int, actor: int):
        scope = (requirements.c.country_id == country_id, requirements.c.requirement_id == requirement_id)
        row = self.db.execute(locked_select(requirements, *scope)).mappings().one_or_none()
        if row is None:
            raise HTTPException(404, "Onboarding requirement not found.")
        # Assignments snapshot the requirement; once any exists, keep the rule and deactivate it instead.
        from api.onboarding_requirements import assignments  # local: that module imports this one

        assigned = self.db.execute(select(func.count()).select_from(assignments).where(
            assignments.c.requirement_id == requirement_id,
        )).scalar_one()
        if assigned:
            raise HTTPException(409, f"This requirement is already assigned to {assigned} employee(s). Deactivate it instead.")
        before = dict(row)
        self.db.execute(delete(requirements).where(*scope))
        self.audit(country_id, actor, "requirement", str(requirement_id), before, None)
        self.db.commit()
        return before


Actor = Annotated[int, Depends(actor_id)]
Db = Annotated[Session, Depends(get_db)]
# Country scope is an authorization change, so it follows the Roles/Permissions admin grant.
PermissionsAdmin = Depends(require_module_permission("permissions", "can_edit"))


class AccessInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    granted: bool


def authorized_store(db: Session, actor: int, country_id: int, *, edit: bool = False) -> CatalogStore:
    store = CatalogStore(db)
    if not store.allows(actor, country_id, "catalog_edit" if edit else "catalog_read"):
        raise HTTPException(403, "Onboarding catalog access not permitted.")
    return store


@router.get("/countries", response_model=list[CountryOption])
def list_countries(actor: Actor, db: Db):
    return CatalogStore(db).countries(actor)


@router.put("/countries/{country_id}", response_model=CountrySetting)
def set_country(country_id: int, payload: CountryInput, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id, edit=True).set_country(country_id, actor, payload.is_enabled)


@router.get("/countries/{country_id}/trades", response_model=list[TradeOption])
def list_trades(country_id: int, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id).trades(country_id)


@router.put("/countries/{country_id}/trades", response_model=TradeOption)
def set_trade(country_id: int, payload: TradeOption, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id, edit=True).set_trade(country_id, actor, payload)


@router.get("/countries/{country_id}/requirements", response_model=list[RequirementOutput])
def list_requirements(country_id: int, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id).list(country_id)


@router.post("/countries/{country_id}/requirements", response_model=RequirementOutput, status_code=201)
def create_requirement(country_id: int, payload: RequirementInput, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id, edit=True).create(country_id, actor, payload)


@router.put("/countries/{country_id}/requirements/{requirement_id}", response_model=RequirementOutput)
def replace_requirement(country_id: int, requirement_id: int, payload: RequirementInput, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id, edit=True).change(country_id, requirement_id, actor, payload)


@router.delete("/countries/{country_id}/requirements/{requirement_id}", response_model=RequirementOutput)
def delete_requirement(country_id: int, requirement_id: int, actor: Actor, db: Db):
    return authorized_store(db, actor, country_id, edit=True).delete(country_id, requirement_id, actor)


@router.get("/access", dependencies=[PermissionsAdmin])
def list_access(db: Db):
    return CatalogStore(db).access()


@router.put("/access/{role_id}/{country_id}", dependencies=[PermissionsAdmin])
def set_access(role_id: int, country_id: int, payload: AccessInput, actor: Actor, db: Db):
    CatalogStore(db).set_access(role_id, country_id, payload.granted, actor)
    return {"role_id": role_id, "country_id": country_id, "granted": payload.granted}
