from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException

from core import onboarding_secure_storage
from core.onboarding_secure_storage import EvidenceStorage, storage_from_environment


def test_storage_disabled_without_explicit_enablement(monkeypatch):
    monkeypatch.delenv("ONBOARDING_FILES_ENABLED", raising=False)
    with pytest.raises(HTTPException) as error:
        storage_from_environment()
    assert (error.value.status_code, error.value.detail) == (503, "Onboarding file storage is unavailable.")


def test_download_ticket_is_bound_to_employee_and_file(tmp_path):
    storage = EvidenceStorage(tmp_path, Fernet.generate_key(), tmp_path / "scanner", {"MX": 30})
    ticket = storage.issue_ticket(actor=4, document_id=11, file_key="first")
    storage.check_ticket(ticket, actor=4, document_id=11, file_key="first")
    for actor, document, key in ((5, 11, "first"), (4, 12, "first"), (4, 11, "other-tenant")):
        with pytest.raises(HTTPException) as denied:
            storage.check_ticket(ticket, actor=actor, document_id=document, file_key=key)
        assert (denied.value.status_code, denied.value.detail) == (404, "Onboarding file not found.")


@pytest.mark.parametrize(('exit_code', 'status'), [(1, 422), (2, 503)])
def test_scan_rejects_detections_and_operational_failures(tmp_path, monkeypatch, exit_code, status):
    monkeypatch.setattr(onboarding_secure_storage.subprocess, 'run', lambda *args, **kwargs: SimpleNamespace(returncode=exit_code))
    storage = EvidenceStorage(tmp_path, Fernet.generate_key(), tmp_path / 'scanner', {'MX': 30})
    with pytest.raises(HTTPException) as denied:
        storage.require_clean(b'synthetic fixture')
    assert denied.value.status_code == status
    assert list(tmp_path.iterdir()) == []


def test_i9_does_not_fall_back_to_general_retention(tmp_path):
    storage = EvidenceStorage(tmp_path, Fernet.generate_key(), tmp_path / 'scanner', {'US': 30})
    with pytest.raises(HTTPException) as denied:
        storage.expires('US', i9=True)
    assert denied.value.status_code == 503


def enable_storage(monkeypatch, tmp_path):
    (tmp_path / "onboarding").mkdir()
    monkeypatch.setattr(onboarding_secure_storage.settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setenv("ONBOARDING_FILES_ENABLED", "1")
    monkeypatch.setenv("ONBOARDING_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("ONBOARDING_RETENTION_DAYS", '{"MX": 30}')
    monkeypatch.delenv("ONBOARDING_CLAMSCAN", raising=False)


def test_scan_switched_off_stores_without_a_scanner(tmp_path, monkeypatch):
    enable_storage(monkeypatch, tmp_path)
    monkeypatch.setenv("ONBOARDING_MALWARE_SCAN", "0")
    monkeypatch.setattr(onboarding_secure_storage.subprocess, "run", lambda *_a, **_k: pytest.fail("scanner was called"))
    storage = storage_from_environment()
    storage.require_clean(b"synthetic fixture")
    assert storage.scanner is None


@pytest.mark.parametrize("value", [None, "1"])
def test_scan_stays_required_by_default(tmp_path, monkeypatch, value):
    enable_storage(monkeypatch, tmp_path)
    if value is None:
        monkeypatch.delenv("ONBOARDING_MALWARE_SCAN", raising=False)
    else:
        monkeypatch.setenv("ONBOARDING_MALWARE_SCAN", value)
    with pytest.raises(HTTPException) as error:
        storage_from_environment()
    assert (error.value.status_code, error.value.detail) == (503, "Onboarding file storage is unavailable.")
