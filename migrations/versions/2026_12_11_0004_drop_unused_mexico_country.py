"""Drop the duplicate "Mexico" country row; "MX" is the canonical one.

Deletes it only when no foreign key references it (checked against every column that references
dbo.countries), so a database where it is in use is left untouched instead of being rewritten.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-11
"""

from alembic import op

from migrations.targets import ALL, applies_to

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TARGETS = ALL


def upgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.execute("""
DECLARE @drop int = (SELECT country_id FROM dbo.countries
                     WHERE LTRIM(RTRIM(name)) COLLATE Latin1_General_CI_AI = N'Mexico');
IF @drop IS NOT NULL AND EXISTS (SELECT 1 FROM dbo.countries WHERE LTRIM(RTRIM(name)) = N'MX')
BEGIN
    DECLARE @sql nvarchar(max), @uses int = 0;
    SELECT @sql = STRING_AGG(CAST(N'SELECT @n = @n + COUNT(*) FROM ' + QUOTENAME(SCHEMA_NAME(t.schema_id)) + N'.'
        + QUOTENAME(t.name) + N' WHERE ' + QUOTENAME(c.name) + N' = @id;' AS nvarchar(max)), N' ')
    FROM sys.foreign_key_columns f
    JOIN sys.tables t ON t.object_id = f.parent_object_id
    JOIN sys.columns c ON c.object_id = f.parent_object_id AND c.column_id = f.parent_column_id
    WHERE f.referenced_object_id = OBJECT_ID('dbo.countries');
    IF @sql IS NOT NULL EXEC sp_executesql @sql, N'@id int, @n int OUTPUT', @drop, @uses OUTPUT;
    IF @uses = 0 DELETE FROM dbo.countries WHERE country_id = @drop;
END
""")


def downgrade() -> None:
    if not applies_to(*TARGETS):
        return
    op.execute("""
IF NOT EXISTS (SELECT 1 FROM dbo.countries WHERE name = N'Mexico')
    INSERT INTO dbo.countries (name) VALUES (N'Mexico');
""")
