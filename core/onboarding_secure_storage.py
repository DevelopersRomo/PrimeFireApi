"""Private, encrypted onboarding evidence; disabled without an explicit deployment policy."""

import base64
import hashlib
import hmac
import json
import logging
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from fastapi import HTTPException

from core.config import settings
from core.file_storage import confine_to

TICKET_TTL_SECONDS = 120
_UNAVAILABLE = "Onboarding file storage is unavailable."
logger = logging.getLogger(__name__)


class EvidenceStorage:
    def __init__(self, root: Path, key: bytes, scanner: Path | None, retention: dict[str, int],
                 i9_retention: dict[str, int] | None = None):
        self.root = root
        self._cipher = Fernet(key)
        link_key = hmac.digest(base64.urlsafe_b64decode(key), b"primefire-onboarding-download-v1", hashlib.sha256)
        self._links = Fernet(base64.urlsafe_b64encode(link_key))
        self.scanner = scanner
        self.retention = retention
        self.i9_retention = i9_retention or {}

    def expires(self, jurisdiction: str | None, *, i9: bool = False) -> datetime:
        policy = self.i9_retention if i9 else self.retention
        if jurisdiction is None or jurisdiction not in policy:
            raise HTTPException(503, "No evidence retention policy for this hiring country.")
        return datetime.now(UTC).replace(tzinfo=None) + timedelta(days=policy[jurisdiction])

    def require_clean(self, content: bytes) -> None:
        if self.scanner is None:  # ONBOARDING_MALWARE_SCAN=0
            return
        try:
            result = subprocess.run(
                [str(self.scanner), "--no-summary", "-"], input=content, timeout=60,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(503, "Onboarding malware scan unavailable.") from exc
        if result.returncode == 1:
            raise HTTPException(422, "The file did not pass the malware scan.")
        if result.returncode != 0:
            raise HTTPException(503, "Onboarding malware scan unavailable.")

    def write(self, content: bytes) -> str:
        file_key = f"{uuid4().hex}.enc"
        path = confine_to(self.root, file_key)
        opened = False
        try:
            with path.open("xb") as file:
                opened = True
                file.write(self._cipher.encrypt(content))
                file.flush()
                os.fsync(file.fileno())
        except OSError as exc:
            if opened:
                self.remove(file_key)
            raise HTTPException(503, _UNAVAILABLE) from exc
        return file_key

    def read(self, file_key: str) -> bytes:
        try:
            return self._cipher.decrypt(confine_to(self.root, file_key).read_bytes())
        except (OSError, InvalidToken) as exc:
            raise HTTPException(404, "Onboarding file not found.") from exc

    def remove(self, file_key: str) -> None:
        try:
            confine_to(self.root, file_key).unlink(missing_ok=True)
        except OSError as exc:
            raise HTTPException(503, _UNAVAILABLE) from exc

    def issue_ticket(self, *, actor: int, document_id: int, file_key: str) -> str:
        return self._links.encrypt(f"{actor}:{document_id}:{file_key}".encode()).decode()

    def check_ticket(self, ticket: str, *, actor: int, document_id: int, file_key: str) -> None:
        expected = f"{actor}:{document_id}:{file_key}".encode()
        try:
            actual = self._links.decrypt(ticket.encode(), ttl=TICKET_TTL_SECONDS)
        except (InvalidToken, ValueError) as exc:
            raise HTTPException(404, "Onboarding file not found.") from exc
        if not hmac.compare_digest(expected, actual):
            raise HTTPException(404, "Onboarding file not found.")


def parse_retention(value: str, jurisdictions: set[str]) -> dict[str, int]:
    policy = json.loads(value)
    if not isinstance(policy, dict) or any(
        country not in jurisdictions or type(days) is not int or not 0 < days <= 36500
        for country, days in policy.items()
    ):
        raise ValueError("Invalid retention configuration")
    return policy


def storage_from_environment() -> EvidenceStorage:
    if os.environ.get("ONBOARDING_FILES_ENABLED") != "1":
        raise HTTPException(503, _UNAVAILABLE)
    root = (Path(settings.UPLOAD_DIR) / "onboarding").resolve()
    scan = os.environ.get("ONBOARDING_MALWARE_SCAN", "1") != "0"
    scanner = Path(os.environ.get("ONBOARDING_CLAMSCAN", "")) if scan else None
    if scanner is None:
        logger.warning("[ONBOARDING] Malware scan is OFF (ONBOARDING_MALWARE_SCAN=0): uploads are stored unscanned")
    try:
        key = os.environ["ONBOARDING_ENCRYPTION_KEY"].encode("ascii")
        retention = parse_retention(os.environ["ONBOARDING_RETENTION_DAYS"], {"PR", "DO", "US", "MX"})
        i9_retention = parse_retention(os.environ.get("ONBOARDING_I9_RETENTION_DAYS", "{}"), {"PR", "US"})
        if not retention:
            raise ValueError("Missing document retention configuration")
        if not root.is_dir() or (scanner is not None and (not scanner.is_absolute() or not scanner.is_file())):
            raise ValueError("Missing private storage or scanner")
        return EvidenceStorage(root, key, scanner, retention, i9_retention)
    except (KeyError, ValueError, TypeError, OSError, UnicodeError) as exc:
        raise HTTPException(503, _UNAVAILABLE) from exc
