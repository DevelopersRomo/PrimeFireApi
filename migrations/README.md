# Database migrations (Alembic)

One migration chain for every database. Each migration says **where its body runs**; every database still records it, so all of them always sit on the same revision.

| Target | Database | Connection settings |
|---|---|---|
| `main` | DevRomo | `DB_*` |
| `primefire` | primefirebd | `PRIMEFIRE_DB_*` |

Run commands from `PrimeFireApi/` with the virtualenv: `venv/Scripts/python -m alembic <command>`.

## Daily use

```bash
alembic current                       # revision of each database
alembic upgrade head                  # apply pending migrations to every database
alembic upgrade head -x targets=main  # only DevRomo
alembic history                       # the chain
```

## Writing a migration

```bash
alembic revision -m "add holiday color"
```

Edit the new file in `versions/` and set `TARGETS`:

```python
TARGETS = ALL           # every database
TARGETS = {"main"}      # DevRomo only (for example, the it.* schema)
TARGETS = {"primefire"} # primefirebd only
```

Keep the `if not applies_to(*TARGETS): return` guard at the top of both `upgrade()` and `downgrade()`. A target name that does not exist fails loudly instead of being skipped.

Write `downgrade()` too, and try it once: `alembic downgrade -1` then `alembic upgrade head`.

## Rules

- **No more hand-run scripts in `bd/sql/` for schema changes.** That folder is history up to the baseline (`0001`).
- Migrations that change existing data must be idempotent or guarded, as in `0002`.
- `tests/test_migration_targets.py` checks every migration: known targets, the guard, and a single linear chain.
- Adding a database: add it to `TARGETS` in `targets.py`, then `alembic stamp <revision it already matches> -x targets=<name>`.

## Note

The API still runs `SQLModel.metadata.create_all` on DevRomo at startup (`bd/connection.py`). It only creates missing tables, but those tables would bypass migrations. Create new tables through a migration.
