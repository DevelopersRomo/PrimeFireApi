"""Group the six onboarding modules under a permission-less "Onboarding RH" menu group.

Roles/Permissions hides parent modules, so `onboarding` must be a leaf to be grantable.
DevRomo already got this from bd/sql/ONBOARDING_RH.sql before the baseline; primefirebd did not.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-11
"""

from alembic import op

from migrations.targets import applies_to

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TARGETS = {"primefire"}

CHILDREN = "N'onboarding', N'onboarding-review', N'onboarding-catalog', N'onboarding-i9', N'onboarding-safety', N'onboarding-retention'"


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.execute(f"""
IF NOT EXISTS (SELECT 1 FROM dbo.modules WHERE module_key = N'onboarding-rh')
    INSERT INTO dbo.modules (module_key, module_name, description, is_active)
    VALUES (N'onboarding-rh', N'Onboarding RH', N'Menu group for Onboarding RH permissions', 1);
DECLARE @group_id int = (SELECT module_id FROM dbo.modules WHERE module_key = N'onboarding-rh');
UPDATE dbo.modules SET parent_module_id = @group_id
WHERE module_key IN ({CHILDREN}) AND (parent_module_id IS NULL OR parent_module_id <> @group_id);
UPDATE dbo.modules SET module_name = N'Onboarding RH Employee Files'
WHERE module_key = N'onboarding' AND module_name = N'Onboarding RH';
""")


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    # Back to the pre-0002 shape: `onboarding` is the parent of the other five.
    op.execute(f"""
DECLARE @parent_id int = (SELECT module_id FROM dbo.modules WHERE module_key = N'onboarding');
UPDATE dbo.modules SET parent_module_id = NULL, module_name = N'Onboarding RH' WHERE module_key = N'onboarding';
UPDATE dbo.modules SET parent_module_id = @parent_id
WHERE module_key IN ({CHILDREN}) AND module_key <> N'onboarding';
DELETE rm FROM dbo.role_modules rm JOIN dbo.modules m ON m.module_id = rm.module_id WHERE m.module_key = N'onboarding-rh';
DELETE FROM dbo.modules WHERE module_key = N'onboarding-rh';
""")
