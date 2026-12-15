"""Onboarding cases can reach a "complete" stage.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-14
"""

from alembic import op

from migrations.targets import ALL, applies_to

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

TARGETS = ALL


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.execute("ALTER TABLE dbo.onboarding_cases DROP CONSTRAINT ck_onb_case_stage")
    op.execute("ALTER TABLE dbo.onboarding_cases ADD CONSTRAINT ck_onb_case_stage "
               "CHECK (stage IN (N'draft', N'submitted', N'complete'))")


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.execute("UPDATE dbo.onboarding_cases SET stage = N'submitted' WHERE stage = N'complete'")
    op.execute("ALTER TABLE dbo.onboarding_cases DROP CONSTRAINT ck_onb_case_stage")
    op.execute("ALTER TABLE dbo.onboarding_cases ADD CONSTRAINT ck_onb_case_stage "
               "CHECK (stage IN (N'draft', N'submitted'))")
