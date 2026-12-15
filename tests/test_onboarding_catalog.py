from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mssql

from api import onboarding_catalog
from api.dependencies import get_authenticated_employee
from bd.dependencies import get_db


def test_country_enablement_requires_an_explicit_catalog_edit(monkeypatch):
    changes = []
    fake = SimpleNamespace(
        allows=lambda actor, country, action: (actor, country, action) == (17, 10, "catalog_edit"),
        set_country=lambda country, actor, enabled: changes.append((country, actor, enabled))
        or {"country_id": country, "is_enabled": enabled},
    )
    app = FastAPI()
    app.include_router(onboarding_catalog.router)
    app.dependency_overrides[get_db] = lambda: fake
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    monkeypatch.setattr(onboarding_catalog, "CatalogStore", lambda db: db)
    client = TestClient(app)
    forbidden = client.put("/catalog/countries/20", json={"is_enabled": True})
    assert (forbidden.status_code, forbidden.json()) == (403, {"detail": "Onboarding catalog access not permitted."})
    assert changes == []
    allowed = client.put("/catalog/countries/10", json={"is_enabled": True})
    assert (allowed.status_code, allowed.json()) == (200, {"country_id": 10, "is_enabled": True})
    assert changes == [(10, 17, True)]


def test_catalog_mutations_require_catalog_grant_for_requested_country(monkeypatch):
    saved = []
    checked = []

    def allows(actor, country, action):
        checked.append((actor, country, action))
        return country == 10 and action in {"catalog_read", "catalog_edit"}

    def create(country, actor, rule):
        saved.append((country, actor, rule.model_dump()))
        return {**rule.model_dump(), "requirement_id": 1, "country_id": country}

    tenant = SimpleNamespace(allows=allows, create=create)
    app = FastAPI()
    app.include_router(onboarding_catalog.router)
    app.dependency_overrides[get_db] = lambda: tenant
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    monkeypatch.setattr(onboarding_catalog, "CatalogStore", lambda db: db)
    client = TestClient(app)
    payload = {"trade": "Electrical", "title": "Electrical training", "kind": "conditional",
               "reason": "When required by task", "owner": "Safety", "requires_file": True}

    denied = client.post("/catalog/countries/20/requirements", json=payload)
    assert (denied.status_code, denied.json()) == (403, {"detail": "Onboarding catalog access not permitted."})
    assert saved == []
    accepted = client.post("/catalog/countries/10/requirements", json=payload)
    assert accepted.status_code == 201
    assert accepted.json() == {**payload, "country_id": 10, "requirement_id": 1,
                               "subtype": None, "i9_evidence": False, "is_active": False, "sources": None}
    assert len(saved) == 1 and saved[0][:2] == (10, 17)
    assert checked == [(17, 20, "catalog_edit"), (17, 10, "catalog_edit")]


def test_trade_list_serializes_parent_and_subtype_without_internal_country_id(monkeypatch):
    rows = [
        {"country_id": 10, "trade": "Fire Sprinklers & Fire Alarms", "subtype": "", "is_enabled": False},
        {"country_id": 10, "trade": "Fire Sprinklers & Fire Alarms", "subtype": "Fire Alarms", "is_enabled": False},
    ]
    db = SimpleNamespace(execute=lambda statement: SimpleNamespace(mappings=lambda: rows))
    store = onboarding_catalog.CatalogStore(db)
    store.allows = lambda actor, country, action: (actor, country, action) == (17, 10, "catalog_read")
    app = FastAPI()
    app.include_router(onboarding_catalog.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    monkeypatch.setattr(onboarding_catalog, "CatalogStore", lambda _: store)
    response = TestClient(app, raise_server_exceptions=False).get("/catalog/countries/10/trades")
    assert response.status_code == 200
    assert response.json() == [
        {"trade": "Fire Sprinklers & Fire Alarms", "subtype": None, "is_enabled": False},
        {"trade": "Fire Sprinklers & Fire Alarms", "subtype": "Fire Alarms", "is_enabled": False},
    ]


def test_requirement_write_and_history_share_a_single_commit():
    journal = []

    def execute(statement):
        journal.append(statement)
        return SimpleNamespace(scalar_one=lambda: 99)

    store = onboarding_catalog.CatalogStore(SimpleNamespace(execute=execute, commit=lambda: journal.append("commit")))
    store.country_exists = lambda country: country == 10
    rule = onboarding_catalog.RequirementInput(
        title="Payroll data", kind="data", reason="Payroll only", owner="Payroll", requires_file=False,
    )
    result = store.create(10, 17, rule)
    assert len(journal) == 3 and journal[-1] == "commit"
    assert journal[0].table is onboarding_catalog.requirements
    assert journal[1].table is onboarding_catalog.changes
    audit = journal[1].compile(dialect=mssql.dialect()).params
    assert audit["actor_id"] == 17 and audit["country_id"] == 10
    assert audit["before_json"] is None and '"requirement_id": 99' in audit["after_json"]
    assert result["requirement_id"] == 99 and result["is_active"] is False


def test_role_country_access_requires_permissions_edit_grant(monkeypatch):
    from api.dependencies import get_current_employee_with_permissions

    granted = []
    fake = SimpleNamespace(
        access=lambda: {"roles": [{"role_id": 3, "role_name": "HR"}], "countries": [{"country_id": 10, "name": "US"}],
                        "grants": []},
        set_access=lambda role, country, value, actor: granted.append((role, country, value, actor)),
    )
    perms = {"permissions": []}
    app = FastAPI()
    app.include_router(onboarding_catalog.router)
    app.dependency_overrides[get_db] = lambda: fake
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    app.dependency_overrides[get_current_employee_with_permissions] = lambda: perms
    monkeypatch.setattr(onboarding_catalog, "CatalogStore", lambda db: db)
    client = TestClient(app)

    denied = client.put("/catalog/access/3/10", json={"granted": True})
    assert (denied.status_code, denied.json()) == (403, {"detail": "Missing 'can_edit' permission for module 'permissions'."})
    assert client.get("/catalog/access").status_code == 403
    assert granted == []

    perms["permissions"] = [{"module_key": "permissions", "permissions": {"can_edit": True}}]
    listed = client.get("/catalog/access")
    assert (listed.status_code, listed.json()["roles"]) == (200, [{"role_id": 3, "role_name": "HR"}])
    allowed = client.put("/catalog/access/3/10", json={"granted": True})
    assert (allowed.status_code, allowed.json()) == (200, {"role_id": 3, "country_id": 10, "granted": True})
    assert granted == [(3, 10, True, 17)]


def test_set_access_inserts_pair_and_audits_once():
    journal = []
    answers = iter([10, 3, None])  # country exists, role exists, pair absent

    class Db:
        def execute(self, statement):
            journal.append(statement)
            return SimpleNamespace(scalar_one_or_none=lambda: next(answers))

        def commit(self):
            journal.append("commit")

    onboarding_catalog.CatalogStore(Db()).set_access(3, 10, True, 17)
    writes = [s for s in journal if s != "commit" and getattr(s, "is_insert", False)]
    assert [w.table for w in writes] == [onboarding_catalog.role_countries, onboarding_catalog.changes]
    assert writes[0].compile(dialect=mssql.dialect()).params == {"role_id": 3, "country_id": 10}
    audit = writes[1].compile(dialect=mssql.dialect()).params
    assert (audit["country_id"], audit["actor_id"], audit["entity_type"], audit["entity_key"]) == (10, 17, "access", "3")
    assert journal[-1] == "commit"


def test_delete_requirement_only_when_no_employee_has_it_assigned():
    rule = {"requirement_id": 5, "country_id": 10, "title": "NDA", "is_active": True}

    def store_with(assigned):
        journal = []

        class Db:
            def execute(self, statement):
                journal.append(statement)
                return SimpleNamespace(mappings=lambda: SimpleNamespace(one_or_none=lambda: rule),
                                       scalar_one=lambda: assigned)

            def commit(self):
                journal.append("commit")

        return onboarding_catalog.CatalogStore(Db()), journal

    store, journal = store_with(2)
    with pytest.raises(HTTPException) as in_use:
        store.delete(10, 5, 17)
    assert (in_use.value.status_code, in_use.value.detail) == (
        409, "This requirement is already assigned to 2 employee(s). Deactivate it instead.")
    assert "commit" not in journal and not any(getattr(s, "is_delete", False) for s in journal)

    store, journal = store_with(0)
    assert store.delete(10, 5, 17) == rule
    deletes = [s for s in journal if getattr(s, "is_delete", False)]
    assert [d.table for d in deletes] == [onboarding_catalog.requirements]
    audit = next(s for s in journal if getattr(s, "is_insert", False)).compile(dialect=mssql.dialect()).params
    assert (audit["entity_type"], audit["entity_key"], audit["after_json"]) == ("requirement", "5", "null")
    assert '"title": "NDA"' in audit["before_json"] and journal[-1] == "commit"


def test_explicit_integer_keys_are_not_identity_columns():
    # SQL Server rejects SET IDENTITY_INSERT on these tables; their keys are supplied by the API.
    from api import onboarding
    assert onboarding_catalog.country_settings.autoincrement_column is None
    assert onboarding.contexts.autoincrement_column is None


def test_requirement_keeps_its_legal_sources():
    from pydantic import ValidationError

    base = {"title": "Form I-9", "kind": "base", "reason": "Eligibility", "owner": "HR", "requires_file": False}
    rule = onboarding_catalog.RequirementInput(**base, sources="[1] USCIS — https://www.uscis.gov")
    assert rule.model_dump()["sources"] == "[1] USCIS — https://www.uscis.gov"
    assert onboarding_catalog.RequirementInput(**base).sources is None
    with pytest.raises(ValidationError):
        onboarding_catalog.RequirementInput(**base, sources="x" * 1001)
    assert "sources" in onboarding_catalog.requirements.c


def test_access_matrix_lists_only_onboarding_jurisdictions():
    seen = []
    db = SimpleNamespace(execute=lambda statement: seen.append(statement) or SimpleNamespace(mappings=lambda: []))
    onboarding_catalog.CatalogStore(db).access()
    sql = seen[1].compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True})
    assert "IN ('DO', 'MX', 'PR', 'US')" in str(sql)  # full-name duplicates such as "United States" stay out
