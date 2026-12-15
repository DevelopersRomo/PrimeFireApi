from datetime import date

from sqlalchemy.dialects import mssql

from core import onboarding_expiry_scheduler as job

TODAY = date(2026, 12, 11)


class FakeDb:
    def __init__(self):
        self.sql = ""

    def execute(self, statement):
        self.sql = str(statement.compile(dialect=mssql.dialect(), compile_kwargs={"literal_binds": True}))
        return self

    def mappings(self):
        return [{"employee_id": 1, "country_id": 4, "credential_expires_on": date(2027, 1, 10), "title": None}]


def test_finds_current_files_expiring_in_exactly_30_or_7_days():
    db = FakeDb()
    rows = job.find_expiring(db, TODAY)
    assert "'2027-01-10'" in db.sql and "'2026-12-18'" in db.sql
    assert "is_current = 1" in db.sql and "purged_at IS NULL" in db.sql
    assert rows[0]["title"] == "Signed contract"


def test_alerts_each_employee_and_one_digest_per_reviewer(monkeypatch):
    rows = [
        {"employee_id": 1, "country_id": 4, "credential_expires_on": date(2026, 12, 18), "title": "Forklift license"},
        {"employee_id": 2, "country_id": 4, "credential_expires_on": date(2027, 1, 10), "title": "OSHA 10"},
    ]

    class FakeDocuments:
        def __init__(self, db):
            pass

        def contact(self, employee_id):
            return f"Employee {employee_id}", (None if employee_id == 2 else "one@x.com")

        def reviewer_emails(self, _country_id, exclude):
            assert exclude in {1, 2}
            return ["hr@x.com", "boss@x.com"]

    sent = []
    monkeypatch.setattr(job, "find_expiring", lambda _db, _today: rows)
    monkeypatch.setattr(job, "Documents", FakeDocuments)
    monkeypatch.setattr(job, "_send", lambda to, subject, body, _profile: sent.append((to, subject, body)) or True)

    assert job.send_expiry_alerts(object(), TODAY, "default") == 3
    assert [to for to, _s, _b in sent] == ["one@x.com", "hr@x.com", "boss@x.com"]
    assert "expires in 7 days" in sent[0][2]
    assert sent[1][1] == "2 onboarding credential(s) expiring soon"
    assert "Employee 2" in sent[1][2] and "OSHA 10" in sent[1][2]


def test_no_expiring_files_sends_nothing(monkeypatch):
    monkeypatch.setattr(job, "find_expiring", lambda _db, _today: [])
    assert job.send_expiry_alerts(object(), TODAY, "default") == 0
