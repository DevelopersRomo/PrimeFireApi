import importlib.util
from pathlib import Path

import pytest

from migrations import targets

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"


def test_applies_to_runs_only_on_declared_targets(monkeypatch):
    monkeypatch.setattr(targets, "current_target", lambda: "primefire")
    assert targets.applies_to("main", "primefire") is True
    assert targets.applies_to("main") is False  # DevRomo-only migration is a no-op on primefirebd
    with pytest.raises(ValueError, match="Unknown migration target"):
        targets.applies_to("devromo")  # a typo must fail loudly, never silently skip


def test_every_migration_declares_known_targets_and_one_linear_chain():
    modules = []
    for path in sorted(VERSIONS.glob("*.py")):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
        if module.revision != "0001":
            assert set(module.TARGETS) <= targets.ALL, path.name
            assert "applies_to(*TARGETS)" in path.read_text(encoding="utf-8"), path.name
    revisions = {m.revision for m in modules}
    parents = [m.down_revision for m in modules]
    assert parents.count(None) == 1, "exactly one base revision"
    assert len(set(parents)) == len(parents), "no branches: each revision has one child at most"
    assert set(parents) - {None} <= revisions, "every parent exists"
