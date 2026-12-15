"""Apply the 0003 reason cleanup to requirement snapshots already assigned to employees.

Assignments copy the catalog text when the catalog is applied, so files created before 0003 still
show internal draft notes such as "(S6)". Only exact old texts are replaced, so downgrade restores them.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

from migrations.targets import ALL, applies_to

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TARGETS = ALL

# Same texts as revision 0003 (REASONS), kept here so this migration does not import another one.
REASONS = {
    "Only when the role requires driving (S6). Upload: Yes if triggered":
        "Only when the role requires driving. Upload: Yes if triggered",
    "Capture signed contract under S6; separate from employee upload progress under the current design. "
    "Upload: No in employee uploader; signed file held by HR":
        "Signed contract, tracked apart from the employee upload progress. Upload: No; signed file held by HR",
    "Only if a justified policy applies. Upload: No in this draft; HR handles the exception":
        "Only if a justified policy applies. Upload: No; HR handles the exception",
}

assignments = sa.table("onboarding_employee_requirements", sa.column("reason"), schema="dbo")


def set_reasons(mapping: dict[str, str]) -> None:
    for old, new in mapping.items():
        op.execute(assignments.update().where(assignments.c.reason == old).values(reason=new))


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    set_reasons(REASONS)


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    set_reasons({new: old for old, new in REASONS.items()})
