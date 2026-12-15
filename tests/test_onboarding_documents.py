from datetime import datetime
from types import SimpleNamespace

import pymupdf
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from api import onboarding_documents as documents
from api.dependencies import get_authenticated_employee
from api.onboarding_documents import required_parts, review_transition
from bd.dependencies import get_db


def test_review_requires_order_and_a_correction_comment():
    with pytest.raises(HTTPException) as wrong_order:
        review_transition("received", "approved", None)
    assert wrong_order.value.status_code == 409
    with pytest.raises(HTTPException) as missing_reason:
        review_transition("in_review", "correction", " ")
    assert missing_reason.value.status_code == 422
    assert review_transition("received", "in_review", None) is None
    assert review_transition("in_review", "correction", "Unreadable") is None
    assert review_transition("in_review", "approved", None) is None


def test_progress_requires_both_parts_of_the_chosen_i9_evidence():
    rule = {"i9_evidence": True}
    assert required_parts(rule, None, {}) == set()
    assert required_parts(rule, "list_a", {"list_b"}) == {"list_a"}
    assert required_parts(rule, "list_b_and_c", {"list_b"}) == {"list_b", "list_c"}
    ordinary = {"i9_evidence": False}
    assert required_parts(ordinary, None, {"front"}) == {"front", "back"}
    assert required_parts(ordinary, None, {"main"}) == {"main"}


@pytest.mark.parametrize('country', ['PR', 'DO', 'US', 'MX'])
def test_synthetic_upload_uses_scope_scan_and_audit_before_commit(monkeypatch, country):
    history = []
    context = {"employee_id": 7, "country_id": 23, "trade": "Electrical", "subtype": None}

    def execute(stmt):
        history.append(getattr(getattr(stmt, 'table', None), 'name', 'query'))
        return SimpleNamespace(scalar_one=lambda: 0 if history[-1] == 'query' else 19)

    db = SimpleNamespace(execute=execute, commit=lambda: history.append('commit'))
    store = SimpleNamespace(
        context=lambda employee, lock=False: context if employee == 7 and lock else None,
        allows=lambda actor, cid, action: (actor, cid, action) == (7, 23, 'own_upload'),
        assignment=lambda ctx, aid: {'requires_file': aid == 21, 'is_applicable': True, 'i9_evidence': False},
        country_code=lambda ctx: country,
        change_case=lambda ctx, **kwargs: history.append(kwargs['stage']),
        record=lambda ctx, actor, action, document, **kwargs: history.append((actor, action, document)),
    )
    storage = SimpleNamespace(
        expires=lambda code, i9=False: history.append((code, i9)) or datetime(2040, 1, 1),
        require_clean=lambda data: history.append('scan'),
        write=lambda data: history.append('encrypt') or 'synthetic-key',
    )
    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=7)
    monkeypatch.setattr(documents, 'Documents', lambda _: store)
    monkeypatch.setattr(documents, 'storage_from_environment', lambda: storage)
    with pymupdf.open() as pdf:
        pdf.new_page()
        content = pdf.tobytes()
    response = TestClient(app).post('/employees/7/documents', files={
        'file': ('credential.pdf', content, 'application/pdf'),
    }, data={'assignment_id': '21', 'slot': 'main'})
    assert response.status_code == 201
    data = response.json()
    assert (data['document_id'], data['version'], data['status'], data['slot']) == (19, 1, 'received', 'main')
    assert 'file_key' not in data and 'uploaded_by' not in data
    assert history == [(country, False), 'scan', 'encrypt', 'query', 'onboarding_files', 'draft', 'onboarding_files', (7, 'uploaded', 19), 'commit']


def test_submit_to_hr_review_requires_every_applicable_file(monkeypatch):
    history, uploaded = [], []
    rules = [
        {"assignment_id": 1, "requires_file": True, "is_applicable": True, "i9_evidence": False},
        {"assignment_id": 2, "requires_file": True, "is_applicable": None, "i9_evidence": False},  # HR has not decided
        {"assignment_id": 3, "requires_file": False, "is_applicable": True, "i9_evidence": False},
    ]
    store = SimpleNamespace(
        context=lambda employee, lock=False: {"employee_id": 7, "country_id": 23},
        allows=lambda actor, country, action: True,
        list_assigned=lambda ctx: rules, case=lambda ctx: None, current_files=lambda ctx: uploaded,
        change_case=lambda ctx, **kwargs: history.append(kwargs["stage"]),
        record=lambda ctx, actor, action: None,
        country_code=lambda ctx: "MX", contact=lambda employee: ("Ana Ruiz", "ana@example.com"),
        reviewer_emails=lambda country, exclude: ["hr1@example.com", "hr2@example.com"],
    )
    sent = []
    monkeypatch.setattr(documents, "notify_onboarding_submitted", lambda **kw: sent.append(kw))
    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(commit=lambda: None)
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=7)
    monkeypatch.setattr(documents, 'Documents', lambda _: store)
    client = TestClient(app)

    blocked = client.put('/employees/7/submission/submitted')
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "Upload the 1 missing required document(s) before submitting to HR review."
    assert history == []
    assert client.put('/employees/7/submission/draft').status_code == 200  # saving a draft is never blocked
    uploaded.append({"assignment_id": 1, "slot": "main", "is_current": True, "status": "received"})
    assert sent == []  # neither the blocked submit nor the draft notifies anyone
    assert client.put('/employees/7/submission/submitted').json() == {"stage": "submitted"}
    assert history == ["draft", "submitted"]
    assert [(m["to_email"], m["employee_name"], m["country_code"]) for m in sent] == [
        ("hr1@example.com", "Ana Ruiz", "MX"), ("hr2@example.com", "Ana Ruiz", "MX")]


def test_subjects_without_search_lists_scoped_employees_for_hr():
    from types import SimpleNamespace
    from sqlalchemy.dialects import mssql
    from api import onboarding_documents

    seen = []
    db = SimpleNamespace(execute=lambda statement: seen.append(statement) or SimpleNamespace(mappings=lambda: []))
    assert onboarding_documents.find_subjects(actor=17, db=db, search="", department=None) == []
    sql = str(seen[0].compile(dialect=mssql.dialect()))
    assert "onboarding_role_countries" in sql  # HR sees in-scope employees, not only themselves
    assert "employees.employee_id = " in sql   # and the actor still sees their own record


def test_subjects_flag_the_actor_so_the_ui_hides_self_setup():
    rows = [{"employee_id": 17, "country_id": 4, "department": "IT", "context_employee_id": None,
             "display_name": "Me", "first_name": None, "last_name": None, "stage": None},
            {"employee_id": 18, "country_id": 4, "department": "IT", "context_employee_id": 18,
             "display_name": "Other", "first_name": None, "last_name": None, "stage": "complete"}]
    db = SimpleNamespace(execute=lambda statement: SimpleNamespace(mappings=lambda: rows))
    found = documents.find_subjects(actor=17, db=db, search="", department=None)
    assert [(s["employee_id"], s["is_self"], s["stage"]) for s in found] == [(17, True, None), (18, False, "complete")]


@pytest.mark.parametrize("finder", ["review_queue", "find_subjects"])
def test_employee_lists_keep_complete_files_but_put_them_last(finder):
    from sqlalchemy.dialects import mssql

    seen = []
    db = SimpleNamespace(execute=lambda statement: seen.append(statement) or SimpleNamespace(mappings=list))
    extra = {"offset": 0} if finder == "review_queue" else {}
    getattr(documents, finder)(actor=17, db=db, search="", department=None, **extra)
    sql = str(seen[0].compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))
    assert "stage = N'submitted'" not in sql.split("ORDER BY", 1)[0]
    assert "ORDER BY CASE WHEN (dbo.onboarding_cases.stage = N'complete') THEN 1 ELSE 0 END" in sql


def test_review_queue_returns_the_stage_for_the_done_mark():
    rows = [{"employee_id": 18, "country_id": 4, "display_name": "Other", "department": "IT", "stage": "complete"}]
    db = SimpleNamespace(execute=lambda _statement: SimpleNamespace(mappings=lambda: rows))
    assert documents.review_queue(actor=17, db=db, search="", department=None, offset=0)[0]["stage"] == "complete"


def test_correction_request_emails_the_employee_without_the_comment(monkeypatch):
    record = {"document_id": 5, "assignment_id": 3, "slot": "main", "version": 1, "is_current": True,
              "filename": "id.pdf", "media_type": "application/pdf", "status": "in_review", "uploaded_at": None,
              "credential_expires_on": None, "review_comment": None, "reviewed_at": None, "uploaded_by": 7}
    store = SimpleNamespace(
        context=lambda employee, lock=False: {"employee_id": 7, "country_id": 23},
        allows=lambda actor, country, action: True, can_read=lambda ctx, actor: True,
        document=lambda ctx, doc, actor, lock=False: record,
        case=lambda ctx: {"stage": "submitted", "i9_choice": None},
        assignment=lambda ctx, aid: {"is_applicable": True, "i9_evidence": False, "title": "Official ID"},
        list_assigned=lambda ctx: [{"assignment_id": 3, "requires_file": True, "is_applicable": True,
                                    "i9_evidence": False}], current_files=lambda ctx: [],
        record=lambda *args, **kwargs: None, contact=lambda employee: ("Ana Ruiz", "ana@example.com"),
    )
    sent = []
    monkeypatch.setattr(documents, "Documents", lambda _: store)
    monkeypatch.setattr(documents, "notify_onboarding_correction", lambda **kw: sent.append(kw))
    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(execute=lambda statement: None, commit=lambda: None)
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=9)
    client = TestClient(app)
    url = '/employees/7/documents/5/review'
    assert client.put(url, json={"status": "approved"}).status_code == 200
    assert sent == []  # only a correction request notifies the employee
    record["status"] = "in_review"
    assert client.put(url, json={"status": "correction", "comment": "Photo is unreadable"}).status_code == 200
    assert sent == [{"document_title": "Official ID", "to_email": "ana@example.com", "app_url": sent[0]["app_url"]}]
    assert "Photo is unreadable" not in str(sent)


def test_dashboard_counts_files_per_country_and_stage_within_review_scope():
    from sqlalchemy.dialects import mssql

    from api.onboarding_documents import dashboard

    class FakeDb:
        def execute(self, statement):
            self.sql = str(statement.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))
            return self

        def mappings(self):
            return [{"country_id": 4, "country": "MX", "stage": "not_started", "employees": 2, "oldest_days": 9}]

    db = FakeDb()
    assert dashboard(7, db) == [{"country_id": 4, "country": "MX", "stage": "not_started", "employees": 2, "oldest_days": 9}]
    assert "employee_roles.employee_id = 7" in db.sql and "'onboarding-review'" in db.sql
    assert "coalesce(dbo.onboarding_cases.stage, 'not_started')" in db.sql
    assert "LEFT OUTER JOIN dbo.onboarding_cases" in db.sql


@pytest.mark.parametrize(("other_status", "completes"), [("approved", True), ("in_review", False), ("correction", False)])
def test_approving_the_last_required_document_completes_the_file(monkeypatch, other_status, completes):
    rules = [{"assignment_id": 1, "requires_file": True, "is_applicable": True, "i9_evidence": False},
             {"assignment_id": 2, "requires_file": True, "is_applicable": True, "i9_evidence": False},
             {"assignment_id": 3, "requires_file": True, "is_applicable": False, "i9_evidence": False}]
    record = {"document_id": 5, "assignment_id": 2, "slot": "main", "version": 1, "is_current": True,
              "filename": "id.pdf", "media_type": "application/pdf", "status": "in_review", "uploaded_at": None,
              "credential_expires_on": None, "review_comment": None, "reviewed_at": None, "uploaded_by": 7}
    # current_files reads after the update, so the document being approved is already approved there.
    rows = [{"assignment_id": 1, "slot": "main", "is_current": True, "status": other_status},
            {"assignment_id": 2, "slot": "main", "is_current": True, "status": "approved"}]
    stages, events = [], []
    store = SimpleNamespace(
        context=lambda employee, lock=False: {"employee_id": 7, "country_id": 23},
        allows=lambda actor, country, action: True, can_read=lambda ctx, actor: True,
        document=lambda ctx, doc, actor, lock=False: record,
        case=lambda ctx: {"stage": "submitted", "i9_choice": None},
        assignment=lambda ctx, aid: {"is_applicable": True, "i9_evidence": False, "title": "Official ID"},
        list_assigned=lambda ctx: rules, current_files=lambda ctx: rows,
        change_case=lambda ctx, **kwargs: stages.append(kwargs["stage"]),
        record=lambda ctx, actor, action, *args, **kwargs: events.append(action),
    )
    monkeypatch.setattr(documents, "Documents", lambda _: store)
    app = FastAPI()
    app.include_router(documents.router)
    app.dependency_overrides[get_db] = lambda: SimpleNamespace(execute=lambda statement: None, commit=lambda: None)
    app.dependency_overrides[get_authenticated_employee] = lambda: SimpleNamespace(employee_id=9)

    assert TestClient(app).put('/employees/7/documents/5/review', json={"status": "approved"}).status_code == 200
    assert stages == (["complete"] if completes else [])
    assert events == (["approved", "complete"] if completes else ["approved"])
