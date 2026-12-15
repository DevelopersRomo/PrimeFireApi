"""Run every revision against each database target in turn.

Pick targets with ``-x targets=main`` or ``-x targets=main,primefire`` (default: all targets).
"""

import logging
from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv

from migrations.targets import ALL, TARGETS

load_dotenv()
if context.config.config_file_name:
    fileConfig(context.config.config_file_name)

from bd.connection import create_engine_from_env  # needs the .env loaded first


def selected_targets() -> list[str]:
    raw = context.get_x_argument(as_dictionary=True).get("targets")
    names = [name.strip() for name in raw.split(",") if name.strip()] if raw else sorted(ALL)
    unknown = set(names) - ALL
    if unknown:
        raise SystemExit(f"Unknown target(s): {sorted(unknown)}. Known: {sorted(ALL)}")
    return names


def run(target: str) -> None:
    engine = create_engine_from_env(TARGETS[target])
    with engine.connect() as connection:
        context.configure(connection=connection, target_name=target, version_table_schema="dbo")
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) mode is not supported; run against the databases.")

for name in selected_targets():
    logging.getLogger("alembic").info("== target: %s", name)
    run(name)
