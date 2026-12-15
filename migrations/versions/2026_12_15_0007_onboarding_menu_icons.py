"""Menu icons for the Onboarding modules (Material Symbols names).

Only fills icons that are still empty, so an icon set by hand is kept; downgrade clears only these values.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

from migrations.targets import ALL, applies_to

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TARGETS = ALL

ICONS = {
    "onboarding-rh": "how_to_reg",
    "onboarding": "upload_file",
    "onboarding-review": "fact_check",
    "onboarding-safety": "engineering",
    "onboarding-catalog": "checklist",
    "onboarding-i9": "badge",
    "onboarding-retention": "inventory_2",
}

modules = sa.table("modules", sa.column("module_key"), sa.column("icon"), schema="dbo")


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    for key, icon in ICONS.items():
        op.execute(modules.update().where(
            modules.c.module_key == key, sa.or_(modules.c.icon.is_(None), modules.c.icon == ""),  # noqa: PLC1901 (SQL comparison)
        ).values(icon=icon))


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    for key, icon in ICONS.items():
        op.execute(modules.update().where(modules.c.module_key == key, modules.c.icon == icon).values(icon=None))
