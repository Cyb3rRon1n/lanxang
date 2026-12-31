import time
from pathlib import Path

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from lanxang.database.engine import DATABASE_PATH, engine as default_engine
from lanxang.database.models import Base


# create_all() only creates tables that don't exist yet - it never alters an
# existing table's columns. A column added to a model after devices already
# shipped (connection, uplink_id) needs an explicit ALTER for every database
# that predates it; keyed by column name so a second run is a no-op.
DEVICE_COLUMN_MIGRATIONS = {
    "connection": "VARCHAR NOT NULL DEFAULT 'unknown'",
    "uplink_id": "INTEGER REFERENCES devices(id)",
}
ALERT_COLUMN_MIGRATIONS = {
    "acked_at": "DATETIME",
}
UPDATE_JOB_COLUMN_MIGRATIONS = {
    "in_window": "BOOLEAN NOT NULL DEFAULT 0",
    "window_start": "DATETIME",
    "missed_nights": "INTEGER NOT NULL DEFAULT 0",
    "checked_at": "DATETIME",
    "waiting": "VARCHAR NOT NULL DEFAULT ''",
    "snapshot": "VARCHAR NOT NULL DEFAULT '{}'",
    "restart_at": "DATETIME",
    "restart_now_at": "DATETIME",
}
ALERT_QUIET_COLUMN_MIGRATIONS = {
    "reason": "VARCHAR NOT NULL DEFAULT ''",
    "alert_key": "VARCHAR NOT NULL DEFAULT ''",
}

# Before 2.0, event types were stored as atlas.* and sources as Atlas*: renamed once on the first start.
# A range (not LIKE, which is case-insensitive) so the check reads ix_events_type_time and takes no write lock.
OLD_EVENTS = "event_type >= 'atlas.' AND event_type < 'atlas/'"
OLD_SOURCES = ("AtlasAnalyzer", "AtlasChat", "AtlasWeb", "AtlasAdvisor")
CREATE_ATTEMPTS = 10  # create_all retries when another process is creating the same tables
_HEALED = set()     # database URLs checked by this process: every store read calls initialize_database()


def _migrate_table(engine, table, migrations):

    existing = {column["name"] for column in inspect(engine).get_columns(table)}

    with engine.begin() as connection:

        for column, definition in migrations.items():

            if column in existing:
                continue

            try:
                connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))

            except OperationalError as error:

                # the web and scan containers share this database and can both
                # start the migration at once; both read `existing` before
                # either ALTERs, so the loser hits exactly this error, which
                # means the column is already there - not a real failure.
                if "duplicate column name" not in str(error).lower():
                    raise


def _heal_event_types(engine):

    url = str(engine.url)
    if url in _HEALED:
        return

    with engine.connect() as connection:
        found = connection.execute(text(f"SELECT 1 FROM events WHERE {OLD_EVENTS} LIMIT 1")).first()

    if found:
        with engine.begin() as connection:
            connection.execute(text(f"UPDATE events SET event_type = 'lanxang.' || substr(event_type, 7) "
                                    f"WHERE {OLD_EVENTS}"))
            for source in OLD_SOURCES:
                connection.execute(text("UPDATE events SET source = :new WHERE source = :old"),
                                   {"new": "Lanxang" + source[5:], "old": source})
    _HEALED.add(url)


def initialize_database(engine=None):
    """
    Create any tables missing from the target database. Safe to call
    repeatedly - SQLAlchemy only creates tables that don't already exist.

    Every real call site (KnowledgeStore/KnowledgeQueries) passes its own
    module-bound `engine` explicitly rather than relying on the default
    argument, and that bound name is the same object as `default_engine`
    unless a test has monkeypatched it - so the directory-creation check
    has to compare identity against `default_engine`, not against `None`,
    or it would never fire in real usage.
    """

    if engine is None:
        engine = default_engine

    if _ready_key(engine) in _READY:      # every store calls this; the work is needed once per file per process
        return

    if engine is default_engine:

        DATABASE_PATH.parent.mkdir(
            parents=True,
            exist_ok=True
        )

    # The web and scan containers start together on a fresh volume; create_all checks then creates, one
    # table at a time, so the loser can hit a table the winner just made - and again on the next one
    # while the winner is still going. Retry until it sees them all; anything but "already exists" is real.
    for attempt in range(CREATE_ATTEMPTS):

        try:
            Base.metadata.create_all(
                engine
            )
            break

        except OperationalError as error:

            if "already exists" not in str(error).lower() or attempt == CREATE_ATTEMPTS - 1:
                raise

            time.sleep(0.05)

    _migrate_table(engine, "devices", DEVICE_COLUMN_MIGRATIONS)
    _migrate_table(engine, "alerts", ALERT_COLUMN_MIGRATIONS)
    _migrate_table(engine, "alert_quiet", ALERT_QUIET_COLUMN_MIGRATIONS)
    _migrate_table(engine, "update_jobs", UPDATE_JOB_COLUMN_MIGRATIONS)

    # Indexes for tables that existed before them (create_all only indexes new tables): the newest event of a
    # type (Home, Overview) and the trimming of old rows would otherwise read the whole table.
    with engine.begin() as connection:
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_events_type_time ON events (event_type, created_at)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_events_time ON events (created_at)"))
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_environment_time ON environment (created_at)"))
        # with ok in it, a month of checks is counted from the index alone
        connection.execute(text("CREATE INDEX IF NOT EXISTS ix_uptime_name_time_ok ON uptime (name, checked_at, ok)"))
        connection.execute(text("DROP INDEX IF EXISTS ix_uptime_name_time"))

    _heal_event_types(engine)
    if _ready_key(engine):
        _READY.add(_ready_key(engine))


_READY = set()


def _ready_key(engine):
    """The SQLite file this engine writes, while it exists (a deleted file is set up again); None = always set up."""

    database = engine.url.database
    if engine.url.get_backend_name() != "sqlite" or not database or database == ":memory:":
        return None
    path = Path(database).resolve()

    return str(path) if path.exists() else None


__all__ = [
    "initialize_database",
]
