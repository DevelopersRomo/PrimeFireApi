from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mssql

from api import onboarding_requirements as requirements
from api.dependencies import get_authenticated_employee
from bd.dependencies import get_db


def test_assignment_requires_management_for_the_stored_country(monkeypatch):
    writes = []
    stored = {"employee_id": 99, "country_id": 10, "trade": "Electrical", "subtype": None}
    grants = {(20, "manage")}
    fake = SimpleNamespace(
        context=lambda employee, lock=False: stored if employee == 99 else None,
        allows=lambda actor, country, action: actor == 17 and (country, action) in grants,
        assign=lambda context, actor: writes.append((context, actor)) or {"added": 1},
    )
    app = FastAPI()
    app.include_router(requirements.router)
    app.dependency_overrides[get_db] = lambda: fake
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    monkeypatch.setattr(requirements, "AssignmentStore", lambda db: db)
    client = TestClient(app)
    url = "/employees/99/requirements/assign"
    denied = client.post(url, json={"country_id": 20})
    assert (denied.status_code, denied.json()) == (403, {"detail": "Onboarding requirement change not permitted."})
    assert not writes
    grants.add((10, "manage"))
    allowed = client.post(url)
    assert (allowed.status_code, allowed.json()) == (200, {"added": 1})
    assert writes == [(stored, 17)]


def test_employee_cannot_mark_own_conditional_as_not_applicable(monkeypatch):
    writes = []
    fake = SimpleNamespace(
        context=lambda employee, lock=False: {"employee_id": employee, "country_id": 10},
        allows=lambda *_: True,
        decide=lambda *params: writes.append(params),
    )
    app = FastAPI()
    app.include_router(requirements.router)
    app.dependency_overrides[get_db] = lambda: fake
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=17)
    monkeypatch.setattr(requirements, "AssignmentStore", lambda db: db)
    response = TestClient(app).put("/employees/17/requirements/1/applicability", json={
        "is_applicable": False, "reason": "Task not assigned",
    })
    assert (response.status_code, response.json()) == (403, {"detail": "You cannot decide your own requirement applicability."})
    assert not writes


def test_assignment_copies_rules_and_audits_pending_conditionals():
    basic = {"requirement_id": 8, "trade": None, "subtype": None, "title": "Policy",
             "kind": "policy", "reason": "Catalog reason", "owner": "HR", "requires_file": False, "i9_evidence": False}
    conditional = {**basic, "requirement_id": 9, "kind": "conditional", "title": "Training"}
    statements = []
    responses = iter([
        SimpleNamespace(scalar_one_or_none=lambda: True), SimpleNamespace(scalars=lambda: [""]),
        SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: [basic, conditional])),
        SimpleNamespace(scalar_one=lambda: 1), None, SimpleNamespace(scalar_one=lambda: 2), None, None,
    ])

    def execute(statement):
        statements.append(statement)
        return next(responses)

    db = SimpleNamespace(execute=execute, commit=lambda: statements.append("commit"))
    context = {"employee_id": 99, "country_id": 10, "trade": "Electrical", "subtype": None}
    assert requirements.AssignmentStore(db).assign(context, 17) == {"added": 2}
    basic["reason"] = "Changed in the catalog"
    dialect = mssql.dialect()
    selection = str(statements[2].compile(dialect=dialect))
    assert "NOT IN" in selection and "onboarding_catalog_requirements.is_active = 1" in selection
    assert statements[3].compile(dialect=dialect).params["reason"] == "Catalog reason"
    assert statements[3].compile(dialect=dialect).params["is_applicable"] is True
    assert statements[5].compile(dialect=dialect).params["is_applicable"] is None
    assert statements[4].table is requirements.assignment_events
    assert statements[6].compile(dialect=dialect).params["actor_id"] == 17
    reopen = statements[7].compile(dialect=dialect, compile_kwargs={"literal_binds": True})
    assert "UPDATE dbo.onboarding_cases SET stage=N'draft'" in str(reopen)  # new requirements reopen the file
    assert "onboarding_cases.employee_id = 99" in str(reopen) and "onboarding_cases.stage != N'draft'" in str(reopen)
    assert statements[8:] == ["commit"]
