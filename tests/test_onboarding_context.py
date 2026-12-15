from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import onboarding
from api.dependencies import get_authenticated_employee
from bd.dependencies import get_db


@dataclass
class Tenant:
    employees: set[int] = field(default_factory=lambda: {1, 2})
    countries: set[int] = field(default_factory=lambda: {10, 20})
    contexts: dict = field(default_factory=dict)
    grants: set[tuple[int, str]] = field(default_factory=set)
    writes: int = 0
    assigned: set[int] = field(default_factory=set)

    def employee_exists(self, employee_id):
        return employee_id in self.employees

    def country_exists(self, country_id):
        return country_id in self.countries

    def has_requirements(self, employee_id):
        return employee_id in self.assigned

    def load(self, employee_id):
        return self.contexts.get(employee_id)

    def allows(self, employee_id, country_id, action):
        assert employee_id == 1
        return (country_id, action) in self.grants

    def save(self, employee_id, existing, payload, actor_id):
        self.writes += 1
        result = {**payload.model_dump(), "employee_id": employee_id, "updated_by": actor_id}
        self.contexts[employee_id] = result
        return result


URL = "/onboarding/employees/{}/context"
PAYLOAD = {"country_id": 10, "location": "Test site", "trade": "Electrical"}


@pytest.fixture
def setup(monkeypatch):
    state = SimpleNamespace(tenant=Tenant())
    app = FastAPI()
    app.include_router(onboarding.router, prefix="/onboarding")
    app.dependency_overrides[get_db] = lambda: state.tenant
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=1)
    monkeypatch.setattr(onboarding, "ContextStore", lambda db: db)
    return TestClient(app), state


def test_own_context_is_not_permission_to_read_other_employees(setup):
    client, state = setup
    state.tenant.grants.add((10, "own_view"))
    for employee_id in (1, 2):
        state.tenant.contexts[employee_id] = {
            **PAYLOAD, "employee_id": employee_id, "updated_by": 2,
        }
    own = client.get(URL.format(1))
    assert own.status_code == 200
    assert own.json() == {**PAYLOAD, "employee_id": 1, "updated_by": 2, "project": None, "subtype": None}
    another = client.get(URL.format(2))
    assert another.status_code == 404
    assert another.json() == {"detail": "Onboarding context not found."}
    assert state.tenant.writes == 0


def test_context_write_requires_scoped_management_not_employee_view(setup):
    client, state = setup
    state.tenant.grants.add((10, "own_view"))
    denied = client.put(URL.format(2), json=PAYLOAD)
    assert denied.status_code == 403
    assert denied.json() == {"detail": "Onboarding context change not permitted."}
    assert state.tenant.writes == 0 and not state.tenant.contexts

    state.tenant.grants.add((10, "manage"))
    allowed = client.put(URL.format(2), json=PAYLOAD)
    assert allowed.status_code == 200
    assert allowed.json() == {**PAYLOAD, "employee_id": 2, "updated_by": 1, "project": None, "subtype": None}
    assert state.tenant.writes == 1

    for old, new in ((20, 10), (10, 20)):
        state.tenant.contexts[2]["country_id"] = old
        move = client.put(URL.format(2), json={**PAYLOAD, "country_id": new})
        assert move.status_code == 403
        assert move.json() == {"detail": "Onboarding context change not permitted."}
        assert state.tenant.writes == 1 and state.tenant.contexts[2]["country_id"] == old


def test_same_employee_id_resolves_only_in_selected_tenant(setup):
    client, state = setup
    state.tenant.grants.add((10, "manage"))
    assert client.put(URL.format(2), json=PAYLOAD).status_code == 200
    first = state.tenant
    state.tenant = Tenant()
    state.tenant.grants.add((10, "manage"))
    response = client.get(URL.format(2))
    assert response.status_code == 404
    assert response.json() == {"detail": "Onboarding context not found."}
    assert first.writes == 1 and state.tenant.writes == 0 and not state.tenant.contexts


def test_impersonated_context_request_is_rejected(setup):
    client, state = setup
    response = client.put(URL.format(2), json=PAYLOAD, headers={"X-Impersonate-Grant": "not-used"})
    assert response.status_code == 403
    assert response.json() == {"detail": "Onboarding does not allow impersonation."}
    assert not state.tenant.contexts and state.tenant.writes == 0


def test_upload_distinguishes_own_and_delegated_country_grants():
    tenant = Tenant(grants={(10, "own_upload")})
    assert onboarding.require_upload(tenant, 1, 1, 10) is None
    for employee_id, country_id in ((2, 10), (1, 20)):
        with pytest.raises(HTTPException) as denied:
            onboarding.require_upload(tenant, 1, employee_id, country_id)
        assert denied.value.status_code == 403
        assert denied.value.detail == "Onboarding upload not permitted."
    tenant.grants.add((10, "staff_upload"))
    assert onboarding.require_upload(tenant, 1, 2, 10) is None
    assert tenant.writes == 0


def test_reviewer_must_not_be_uploader_even_with_review_grant():
    tenant = Tenant(grants={(10, "review")})
    with pytest.raises(HTTPException) as exc:
        onboarding.require_review(tenant, 1, 10, employee_id=3, uploaded_by=1)
    assert exc.value.status_code == 403
    assert exc.value.detail == "You cannot approve evidence you uploaded."
    with pytest.raises(HTTPException) as own_evidence:
        onboarding.require_review(tenant, 1, 10, employee_id=1, uploaded_by=2)
    assert own_evidence.value.status_code == 403
    assert own_evidence.value.detail == "You cannot approve your own onboarding evidence."
    assert onboarding.require_review(tenant, 1, 10, employee_id=3, uploaded_by=2) is None
    with pytest.raises(HTTPException) as unscoped:
        onboarding.require_review(tenant, 1, 20, employee_id=3, uploaded_by=2)
    assert unscoped.value.status_code == 403
    assert unscoped.value.detail == "Onboarding review not permitted."
    assert tenant.writes == 0


def test_manager_cannot_set_up_their_own_onboarding(setup):
    client, state = setup
    state.tenant.grants.add((10, "manage"))
    own = client.put(URL.format(1), json=PAYLOAD)
    assert (own.status_code, own.json()) == (403, {"detail": "You cannot set up your own onboarding."})
    assert state.tenant.writes == 0 and not state.tenant.contexts


def test_manager_cannot_apply_the_catalog_to_themselves():
    from api.onboarding_requirements import manage_context

    store = SimpleNamespace(context=lambda employee, lock=False: {"employee_id": employee, "country_id": 10},
                            allows=lambda actor, country, action: True)
    with pytest.raises(HTTPException) as own:
        manage_context(store, 7, 7)
    assert (own.value.status_code, own.value.detail) == (403, "You cannot set up your own onboarding.")
    assert manage_context(store, 8, 7)["employee_id"] == 8


def test_country_locks_once_the_catalog_is_applied_but_trade_can_change(setup):
    client, state = setup
    state.tenant.grants.update({(10, "manage"), (20, "manage")})
    state.tenant.contexts[2] = {**PAYLOAD, "project": None, "subtype": None, "employee_id": 2, "updated_by": 1}
    state.tenant.assigned.add(2)
    locked = client.put(URL.format(2), json={**PAYLOAD, "country_id": 20})
    assert (locked.status_code, locked.json()["detail"]) == (
        409, "The hiring country is locked once the catalog is applied.")
    assert state.tenant.writes == 0
    # A new trade/subtype shows that trade's requirements; the previous trade's files stay in history.
    moved = client.put(URL.format(2), json={**PAYLOAD, "trade": "Plumbing", "subtype": "Gas", "location": "New site"})
    assert moved.status_code == 200 and state.tenant.writes == 1


def test_country_and_trade_stay_editable_before_the_catalog(setup):
    client, state = setup
    state.tenant.grants.update({(10, "manage"), (20, "manage")})
    state.tenant.contexts[2] = {**PAYLOAD, "project": None, "subtype": None, "employee_id": 2, "updated_by": 1}
    assert client.put(URL.format(2), json={**PAYLOAD, "country_id": 20}).status_code == 200
