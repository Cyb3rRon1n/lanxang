import os
from pathlib import Path

from sqlalchemy import create_engine, event


DATABASE_PATH = Path(
    "inventory/lanxang.db"
)
OLD_DATABASE_PATH = DATABASE_PATH.with_name("atlas.db")   # the file's name before 2.0


def move_old_database(path=DATABASE_PATH, old=OLD_DATABASE_PATH):
    """
    Before 2.0 the database was inventory/atlas.db: rename it once, before anything opens it. The write-ahead log
    goes first and the main file last, so when the web and scan containers both start at once and race, either
    one finishing leaves a whole database; the loser's renames find nothing and are skipped.
    """

    if path.exists() or not old.exists():
        return
    for suffix in ("-wal", ""):
        try:
            os.replace(f"{old}{suffix}", f"{path}{suffix}")
        except FileNotFoundError:
            pass
    try:
        os.remove(f"{old}-shm")   # SQLite rebuilds the shared-memory index from the log
    except FileNotFoundError:
        pass


move_old_database()


DATABASE_URL = (
    f"sqlite:///{DATABASE_PATH}"
)


engine = create_engine(
    DATABASE_URL,
    echo=False
)


def enable_wal(target_engine):
    """
    WAL + a 30s busy timeout on every new connection: the lanxang web container
    and the lanxang-scan container write the same SQLite file, and the default
    rollback journal would make one of them fail with "database is locked".
    """

    @event.listens_for(target_engine, "connect")
    def _pragmas(dbapi_connection, _record):

        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")   # a nightly clean-up on a slow disk held it over 5 s
        cursor.execute("PRAGMA journal_size_limit=16777216")   # a checkpoint shrinks the -wal file back to 16 MB
        cursor.close()


enable_wal(engine)
