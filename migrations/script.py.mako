"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision | comma,n}
Create Date: ${create_date}
"""

import sqlalchemy as sa
from alembic import op

from migrations.targets import ALL, applies_to

revision = ${repr(up_revision)}
down_revision = ${repr(down_revision)}
branch_labels = ${repr(branch_labels)}
depends_on = ${repr(depends_on)}

# Databases where this migration's body runs: ALL, or a subset such as {"main"} (DevRomo only).
# Every database still records this revision, so all of them stay on the same chain.
TARGETS = ALL


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    ${downgrades if downgrades else "pass"}
