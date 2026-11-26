from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import sqlite3
from typing import Callable, Iterable


class StoreUnavailable(RuntimeError):
    def __init__(self, side: str):
        super().__init__(side)
        self.side = side


def _is_unavailable(error: sqlite3.OperationalError) -> bool:
    name = getattr(error, 'sqlite_errorname', '') or ''
    if name:
        return name.startswith((
            'SQLITE_BUSY', 'SQLITE_LOCKED', 'SQLITE_CANTOPEN',
            'SQLITE_IOERR', 'SQLITE_READONLY', 'SQLITE_FULL',
        ))
    return str(error).startswith((
        'database is locked', 'database table is locked',
        'unable to open database file', 'disk I/O error',
        'attempt to write a readonly database', 'database or disk is full',
    ))


@contextmanager
def _connect(path: Path, side: str, mode: str):
    connection = None
    try:
        connection = sqlite3.connect(
            f'{path.as_uri()}?mode={mode}', uri=True,
            timeout=2.0, isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys = ON')
        yield connection
    except sqlite3.OperationalError as error:
        if _is_unavailable(error):
            raise StoreUnavailable(side) from error
        raise
    finally:
        if connection is not None:
            connection.close()


@dataclass(frozen=True)
class PortDatabases:
    entry_path: Path
    exit_path: Path

    def __post_init__(self):
        entry = Path(self.entry_path).resolve()
        exit_path = Path(self.exit_path).resolve()
        if entry == exit_path or (
            entry.exists() and exit_path.exists() and entry.samefile(exit_path)
        ):
            raise ValueError('entry and exit require separate database files')
        object.__setattr__(self, 'entry_path', entry)
        object.__setattr__(self, 'exit_path', exit_path)

    def open_entry(self, *, writable: bool = False):
        return _connect(self.entry_path, 'entry', 'rw' if writable else 'ro')

    def open_exit(self, *, writable: bool = False):
        return _connect(self.exit_path, 'exit', 'rw' if writable else 'ro')


@contextmanager
def write_transaction(connection: sqlite3.Connection):
    connection.execute('BEGIN IMMEDIATE')
    try:
        yield
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise


Initializer = Callable[[sqlite3.Connection], None]


def initialize_databases(
    databases: PortDatabases,
    *,
    entry_initializers: Iterable[Initializer],
    exit_initializers: Iterable[Initializer],
) -> None:
    for path, side, initializers in (
        (databases.entry_path, 'entry', entry_initializers),
        (databases.exit_path, 'exit', exit_initializers),
    ):
        with _connect(path, side, 'rwc') as connection:
            with write_transaction(connection):
                for initialize in initializers:
                    initialize(connection)
