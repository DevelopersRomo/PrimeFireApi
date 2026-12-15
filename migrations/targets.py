"""Database targets for migrations.

Every target records every revision, so all databases stay on one linear chain.
A migration chooses where its body runs with ``applies_to``; elsewhere it is a no-op.
"""

from alembic import op

# Target name -> environment prefix read by bd.connection.create_engine_from_env.
TARGETS = {
    "main": "DB",  # DevRomo
    "primefire": "PRIMEFIRE_DB",  # primefirebd
}
ALL = frozenset(TARGETS)


def current_target() -> str:
    return op.get_context().opts["target_name"]


def applies_to(*targets: str) -> bool:
    """True when this run's database is one of ``targets``; call it first in upgrade/downgrade."""
    unknown = set(targets) - ALL
    if unknown:
        raise ValueError(f"Unknown migration target(s): {sorted(unknown)}. Known: {sorted(ALL)}")
    return current_target() in targets
