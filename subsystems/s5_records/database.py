"""SQLite connection setup, table creation and the triggers that make saved records append-only."""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlmodel import Session, SQLModel, create_engine

from subsystems.s5_records import models  # noqa: F401  (registers the tables with SQLModel)

# Database-level protection: finalized records can be added but never changed or deleted,
# even by code with a bug in it. Only a document's chat link may be cleared (when its chat is deleted).
APPEND_ONLY_TRIGGERS = [
    """CREATE TRIGGER IF NOT EXISTS users_no_delete BEFORE DELETE ON users
       BEGIN SELECT RAISE(ABORT, 'Users cannot be deleted; deactivate them instead'); END;""",
    """CREATE TRIGGER IF NOT EXISTS documents_no_delete BEFORE DELETE ON documents
       BEGIN SELECT RAISE(ABORT, 'Finalized documents cannot be deleted'); END;""",
    """CREATE TRIGGER IF NOT EXISTS documents_no_update
       BEFORE UPDATE OF user_id, template_id, title, company, topic, language, created_at ON documents
       BEGIN SELECT RAISE(ABORT, 'Finalized documents cannot be changed'); END;""",
]
for _table in ("document_versions", "export_files", "audit_log"):
    APPEND_ONLY_TRIGGERS += [
        f"""CREATE TRIGGER IF NOT EXISTS {_table}_no_update BEFORE UPDATE ON {_table}
            BEGIN SELECT RAISE(ABORT, '{_table} records cannot be changed'); END;""",
        f"""CREATE TRIGGER IF NOT EXISTS {_table}_no_delete BEFORE DELETE ON {_table}
            BEGIN SELECT RAISE(ABORT, '{_table} records cannot be deleted'); END;""",
    ]

# Extra indexes: version numbers must be unique per document, even if two people finalize at once.
EXTRA_INDEXES = [
    "CREATE UNIQUE INDEX IF NOT EXISTS ux_version_per_document ON document_versions (document_id, version_no)",
]

_engine: Engine | None = None


def _enable_sqlite_features(dbapi_connection, _record) -> None:
    """Turn on foreign keys (off by default in SQLite) and WAL mode for safer concurrent access."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.close()


def init_db(database_path: Path) -> Engine:
    """Open (or create) the database file, create missing tables and install the triggers."""
    global _engine
    database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{database_path}", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", _enable_sqlite_features)
    SQLModel.metadata.create_all(engine)
    with engine.begin() as connection:
        _add_missing_columns(connection)
        for statement in APPEND_ONLY_TRIGGERS + EXTRA_INDEXES:
            connection.execute(text(statement))
        # A random id for this database file, made once. Browser drafts are stored under it, so a draft from a
        # database that was reset can never reappear in a new chat that happens to get the same number.
        connection.execute(text("INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES "
                                "('database_id', :value, CURRENT_TIMESTAMP)"), {"value": secrets.token_hex(8)})
    _engine = engine
    return engine


# Columns added after the first release: (table, column, SQL type). create_all() does not add
# columns to existing tables, so older database files are upgraded here.
ADDED_COLUMNS = [
    ("messages", "document_md", "TEXT"),
    ("users", "session_version", "INTEGER NOT NULL DEFAULT 0"),
    ("users", "must_change_password", "BOOLEAN NOT NULL DEFAULT 0"),
    ("chats", "continues_document_id", "INTEGER"),
    ("custom_templates", "sample_text", "TEXT NOT NULL DEFAULT ''"),
]


def _add_missing_columns(connection) -> None:
    """Upgrade an older database file by adding any columns introduced since it was created."""
    for table, column, sql_type in ADDED_COLUMNS:
        existing = {row[1] for row in connection.execute(text(f"PRAGMA table_info({table})"))}
        if column not in existing:
            connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))


def current_database_path() -> Path:
    """Return the file of the database the app has open (used by backups)."""
    if _engine is None:
        raise RuntimeError("The database has not been opened yet.")
    return Path(_engine.url.database)


def is_initialised() -> bool:
    """True once init_db() has opened the database (command-line tools may run without one)."""
    return _engine is not None


def close_db() -> None:
    """Release the database connection pool (used by tests and on shutdown)."""
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None


@contextmanager
def get_session() -> Iterator[Session]:
    """Open a session that commits on success and rolls back on error."""
    if _engine is None:
        raise RuntimeError("Database not initialised: call init_db() first.")
    with Session(_engine, expire_on_commit=False) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
