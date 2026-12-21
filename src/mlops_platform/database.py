"""Platform database access for SQLite (local) and PostgreSQL (hosted) (MF-073).

The store and the services that keep records (releases, canary runs, drift
checks) write plain SQL with ``?`` placeholders. ``Database`` runs it through
SQLAlchemy on either backend and applies the Alembic migrations in
``mlops_platform/migrations`` when it opens a database, so the schema is
always current.

Choose the database with ``MLOPS_DATABASE_URL``, for example
``postgresql+psycopg://user:password@host:5432/platform?sslmode=require``.
Without it, a SQLite file under ``$MLOPS_HOME`` is used.
"""

import re
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, create_engine, event, make_url, text
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError
from sqlalchemy.schema import MetaData, Table

from mlops_platform.errors import ServiceUnavailableError

MIGRATIONS = Path(__file__).with_name("migrations")
# Placeholders outside quoted strings.
_PLACEHOLDER = re.compile(r"\?(?=(?:[^']*'[^']*')*[^']*$)")

__all__ = ["Database", "IntegrityError"]


class Result:
    """Rows of one statement; each row is a mapping from column to value."""

    def __init__(self, rows: Sequence[Mapping[str, Any]], rowcount: int) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def fetchone(self) -> Mapping[str, Any] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[Mapping[str, Any]]:
        return list(self._rows)


class Session:
    """One transaction; ``execute`` takes SQL with ``?`` placeholders."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def execute(self, sql: str, params: Sequence[Any] = ()) -> Result:
        counter = iter(range(len(params)))
        named = _PLACEHOLDER.sub(lambda _: f":p{next(counter)}", sql)
        result = self._connection.execute(
            text(named), {f"p{i}": value for i, value in enumerate(params)}
        )
        rows = [dict(row) for row in result.mappings()] if result.returns_rows else []
        return Result(rows, result.rowcount)

    def upsert(self, table: str, values: dict[str, Any], keys: list[str]) -> None:
        """Insert a row, or update it when a row with the same ``keys`` exists."""
        target = Table(table, MetaData(), autoload_with=self._connection)
        dialect = self._connection.dialect.name
        insert = postgres_insert if dialect == "postgresql" else sqlite_insert
        statement = insert(target).values(**values)
        statement = statement.on_conflict_do_update(
            index_elements=keys,
            set_={k: v for k, v in values.items() if k not in keys},
        )
        self._connection.execute(statement)


class Database:
    def __init__(self, url: str) -> None:
        self.url = url
        self.is_sqlite = url.startswith("sqlite")
        if self.is_sqlite:
            self.engine: Engine = create_engine(
                url, connect_args={"check_same_thread": False, "timeout": 30}
            )
            event.listen(self.engine, "connect", _sqlite_pragmas)
        else:
            # Fail in seconds, not minutes, when the server is unreachable.
            self.engine = create_engine(
                url,
                pool_pre_ping=True,
                pool_size=5,
                connect_args={"connect_timeout": 5},
            )
        # SQLite allows one writer; serialize this process's transactions.
        self._lock = threading.Lock() if self.is_sqlite else None
        with self._unavailable_as_error():
            self.migrate()

    @contextmanager
    def _unavailable_as_error(self) -> Iterator[None]:
        """Report a lost or unreachable database as ServiceUnavailableError.

        The API turns that into 503 instead of an unexplained 500 (MF-077).
        The message names the database without its password.
        """
        try:
            yield
        except (OperationalError, InterfaceError) as exc:
            where = make_url(self.url).render_as_string(hide_password=True)
            raise ServiceUnavailableError(
                f"The platform database ({where}) is unavailable: "
                f"{str(exc.orig).splitlines()[0] if exc.orig else type(exc).__name__}"
            ) from exc

    @classmethod
    def for_sqlite_file(cls, path: Path) -> "Database":
        path.parent.mkdir(parents=True, exist_ok=True)
        return cls(f"sqlite:///{path}")

    def migrate(self, revision: str = "head") -> None:
        """Apply Alembic migrations up to ``revision``."""
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS))
        config.set_main_option("path_separator", "os")
        with self.engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, revision)

    def current_revision(self) -> str | None:
        with self.engine.connect() as connection:
            row = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).first()
            return None if row is None else str(row[0])

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        if self._lock is None:
            with self._unavailable_as_error(), self.engine.begin() as connection:
                yield Session(connection)
            return
        with (
            self._unavailable_as_error(),
            self._lock,
            self.engine.begin() as connection,
        ):
            yield Session(connection)

    def dispose(self) -> None:
        self.engine.dispose()


def _sqlite_pragmas(connection: Any, _record: Any) -> None:
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
