from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from api.dependencies import (
    get_current_employee,
    get_current_employee_with_permissions,
    require_authentication,
)
from core.config import settings
from main import app
from models.countries import Countries
from models.employees import Employees
from models.time_off import TimeOffBalance, TimeOffNotificationRecipient, TimeOffRequest

URL = "/api/v1/notification-recipients"
ADMIN = {"permissions": [{"module_key": "timeoff", "permissions": {"admin_actions": True}}]}


def _next_monday() -> str:
    today = date.today()  # noqa: DTZ011
    return (today + timedelta(days=7 - today.weekday())).strftime("%Y-%m-%d")


@pytest.fixture
def act_as():
    def _act(employee: Employees, permissions: dict | None = None):
        app.dependency_overrides[get_current_employee] = lambda: employee
        app.dependency_overrides[get_current_employee_with_permissions] = lambda: permissions or {"permissions": []}
        app.dependency_overrides[require_authentication] = lambda: employee

    yield _act
    app.dependency_overrides.pop(get_current_employee, None)
    app.dependency_overrides.pop(get_current_employee_with_permissions, None)
    app.dependency_overrides.pop(require_authentication, None)


@pytest.fixture
def countries(db_session: Session) -> tuple[Countries, Countries]:
    mexico, dominican = Countries(name="Mexico"), Countries(name="Dominican Republic")
    db_session.add(mexico)
    db_session.add(dominican)
    db_session.commit()
    db_session.refresh(mexico)
    db_session.refresh(dominican)
    return mexico, dominican


@pytest.fixture
def mx_employee(db_session: Session, countries) -> Employees:
    emp = Employees(
        email="mx@example.com",
        display_name="Mex Ican",
        manager_email="boss@example.com",
        country_id=countries[0].country_id,
    )
    db_session.add(emp)
    db_session.commit()
    db_session.refresh(emp)
    db_session.add(
        TimeOffBalance(
            employee_id=emp.employee_id,
            absence_type="vacation",
            year=int(_next_monday()[:4]),
            entitled_days="10.00",
            used_days="0.00",
            pending_days="0.00",
            carryover_days="0.00",
        )
    )
    db_session.commit()
    db_session.refresh(emp)
    return emp


@pytest.fixture
def reviewer(db_session: Session) -> Employees:
    emp = Employees(email="reviewer@example.com", display_name="Re Viewer")
    db_session.add(emp)
    db_session.commit()
    db_session.refresh(emp)
    return emp


@pytest.fixture
def recipients(db_session: Session, countries) -> None:
    mexico, dominican = countries
    db_session.add(TimeOffNotificationRecipient(email="all@example.com"))
    db_session.add(TimeOffNotificationRecipient(email="mx-hr@example.com", country_id=mexico.country_id))
    db_session.add(TimeOffNotificationRecipient(email="do-hr@example.com", country_id=dominican.country_id))
    db_session.add(
        TimeOffNotificationRecipient(
            email="mx-approvals@example.com",
            country_id=mexico.country_id,
            on_submitted=False,
            on_rejected=False,
        )
    )
    db_session.add(
        TimeOffNotificationRecipient(
            email="mx-denials@example.com",
            country_id=mexico.country_id,
            on_submitted=False,
            on_approved=False,
        )
    )
    db_session.commit()


@pytest.fixture
def pending_request(db_session: Session, mx_employee: Employees) -> TimeOffRequest:
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")
    request = TimeOffRequest(
        employee_id=mx_employee.employee_id,
        absence_type="vacation",
        time_unit="full_day",
        start_date=_next_monday(),
        end_date=_next_monday(),
        total_days="1.00",
        created_at=now_str,
        updated_at=now_str,
    )
    db_session.add(request)
    db_session.commit()
    db_session.refresh(request)
    return request


def _cc(mock_add_task) -> set[str]:
    cc_email = mock_add_task.call_args.kwargs.get("cc_email")
    return set(cc_email.split(";")) if cc_email else set()


def _submit(client: TestClient, day: str | None = None) -> None:
    day = day or _next_monday()
    payload = {"absence_type": "vacation", "time_unit": "full_day", "start_date": day, "end_date": day}
    response = client.post("/api/v1/requests", json=payload)
    assert response.status_code == 201, response.text


# --- emails ----------------------------------------------------------------


@patch("api.time_off.BackgroundTasks.add_task")
def test_submitted_copies_recipients_of_the_employee_country(
    mock_add_task, act_as, client: TestClient, mx_employee, recipients
):
    act_as(mx_employee)
    _submit(client)

    assert mock_add_task.call_args.kwargs["to_email"] == "boss@example.com"
    assert _cc(mock_add_task) == {settings.SUPPORT_EMAIL, "all@example.com", "mx-hr@example.com"}


@patch("api.time_off.BackgroundTasks.add_task")
def test_approved_copies_recipients_subscribed_to_approvals(
    mock_add_task, act_as, client: TestClient, reviewer, recipients, pending_request
):
    act_as(reviewer, ADMIN)
    response = client.patch(f"/api/v1/requests/{pending_request.request_id}/approve", json={})

    assert response.status_code == 200
    assert mock_add_task.call_args.kwargs["employee_email"] == "mx@example.com"
    assert _cc(mock_add_task) == {"all@example.com", "mx-hr@example.com", "mx-approvals@example.com"}


@patch("api.time_off.BackgroundTasks.add_task")
def test_rejected_copies_recipients_subscribed_to_denials(
    mock_add_task, act_as, client: TestClient, reviewer, recipients, pending_request
):
    act_as(reviewer, ADMIN)
    response = client.patch(f"/api/v1/requests/{pending_request.request_id}/reject", json={})

    assert response.status_code == 200
    assert _cc(mock_add_task) == {"all@example.com", "mx-hr@example.com", "mx-denials@example.com"}


@patch("api.time_off.BackgroundTasks.add_task")
def test_emails_unchanged_without_configured_recipients(
    mock_add_task, act_as, client: TestClient, mx_employee, reviewer, pending_request
):
    act_as(reviewer, ADMIN)
    client.patch(f"/api/v1/requests/{pending_request.request_id}/approve", json={})
    assert mock_add_task.call_args.kwargs["cc_email"] is None

    act_as(mx_employee)
    next_tuesday = (date.fromisoformat(_next_monday()) + timedelta(days=1)).isoformat()
    _submit(client, next_tuesday)
    assert mock_add_task.call_args.kwargs["to_email"] == "boss@example.com"
    assert mock_add_task.call_args.kwargs["cc_email"] == settings.SUPPORT_EMAIL


# --- admin screen ----------------------------------------------------------


def test_recipients_require_time_off_admin(act_as, client: TestClient, mx_employee):
    act_as(mx_employee)

    assert client.get(URL).status_code == 403
    assert client.post(URL, json={"email": "x@example.com"}).status_code == 403
    assert client.put(f"{URL}/1", json={"email": "x@example.com"}).status_code == 403
    assert client.delete(f"{URL}/1").status_code == 403


def test_admin_manages_recipients(act_as, client: TestClient, mx_employee, countries):
    mexico, dominican = countries
    act_as(mx_employee, ADMIN)

    created = client.post(URL, json={"email": "Pepito@Example.com", "country_id": dominican.country_id})
    assert created.status_code == 201
    body = created.json()
    assert body["email"] == "pepito@example.com"
    assert body["country_name"] == "Dominican Republic"
    assert (body["on_submitted"], body["on_approved"], body["on_rejected"]) == (True, True, True)

    updated = client.put(
        f"{URL}/{body['recipient_id']}",
        json={"email": "pepito@example.com", "country_id": mexico.country_id, "on_rejected": False},
    )
    assert updated.status_code == 200
    assert updated.json()["country_name"] == "Mexico"
    assert updated.json()["on_rejected"] is False

    assert [row["email"] for row in client.get(URL).json()] == ["pepito@example.com"]

    assert client.delete(f"{URL}/{body['recipient_id']}").status_code == 204
    assert client.get(URL).json() == []
    assert client.delete(f"{URL}/{body['recipient_id']}").status_code == 404


def test_recipient_payload_is_validated(act_as, client: TestClient, mx_employee, countries):
    act_as(mx_employee, ADMIN)
    mexico = countries[0]

    assert client.post(URL, json={"email": "not-an-email"}).status_code == 422
    assert client.post(URL, json={"email": "a@example.com", "country_id": 99999}).status_code == 422

    assert client.post(URL, json={"email": "a@example.com", "country_id": mexico.country_id}).status_code == 201
    assert client.post(URL, json={"email": "A@example.com", "country_id": mexico.country_id}).status_code == 409
    # Same address for all countries is a different rule, so it is allowed.
    assert client.post(URL, json={"email": "a@example.com"}).status_code == 201
