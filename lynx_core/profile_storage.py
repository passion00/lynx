"""The Lynx 1 profile format. Keep private data inside authenticated SQLCipher pages."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
import threading
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import wraps
from pathlib import Path

try:
    from argon2.low_level import Type, hash_secret_raw
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from sqlcipher3 import dbapi2 as cipher
except (ImportError, OSError):
    cipher = None

DB_ERRORS = (sqlite3.Error,) if cipher is None else (sqlite3.Error, cipher.Error)
OPERATIONAL_ERRORS = ((sqlite3.OperationalError,) if cipher is None
                      else (sqlite3.OperationalError, cipher.OperationalError))
HEADER = "profile.json"
DATABASE = "vault.db"
MAX_HEADER = 2048
FORMAT = "lynx-1"
_ID = re.compile(r"[0-9a-f]{32}")
_CLOSED = "This profile is locked."
_BACKEND = "Encrypted storage unavailable. Check the pinned SQLCipher and security libraries."
_DAMAGED = "Profile is damaged or incomplete. Keep the original and restore a verified backup."


class ProfileError(Exception):
    """Only fixed, user-facing messages belong here."""


@dataclass(frozen=True)
class Profile:
    identifier: str
    name: str
    protected: bool


def validate_id(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ProfileError("Invalid profile identifier.")
    return value


def in_profile_storage(path: Path) -> bool:
    """Recognize profile directories even under a different LYNX_DATA_DIR."""
    return any(
        part.parent.name == "profiles" and (
            _ID.fullmatch(part.name) or part.name.startswith((".stage-", ".lynx-restore-"))
        )
        for part in (path, *path.parents)
    )


def display_name(text: str) -> str:
    if not isinstance(text, str):
        raise ProfileError("Enter a profile name.")
    name = unicodedata.normalize("NFC", text).strip()
    if (not 1 <= len(name) <= 48 or not name.isprintable() or name in (".", "..")
            or any(c in name for c in "/\\")):
        raise ProfileError("Use 1–48 visible characters without path separators.")
    return name


def name_key(name: str) -> str:
    return unicodedata.normalize("NFKC", name).casefold().replace("i\u0307", "i").replace("ı", "i")


def _backend() -> None:
    if cipher is None:
        raise ProfileError(_BACKEND)


def _canonical(data: dict) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _derive(password: str, salt: bytes) -> bytes:
    # RFC 9106, second recommended Argon2id profile. No stored verifier or
    # independent password oracle. The AEAD tag verifies the derived secret.
    _backend()
    if not isinstance(password, str) or len(password) > 1024:
        raise ProfileError("Use a password of at most 1,024 characters.")
    return hash_secret_raw(password.encode(), salt, time_cost=3, memory_cost=65536,
                           parallelism=4, hash_len=32, type=Type.ID)


def wrap(profile: Profile, password: str, key: bytes, *, digest: bytes = b"") -> bytes:
    _backend()
    if profile.protected != bool(password) or len(key) != 32 or len(digest) not in (0, 32):
        raise ProfileError("Password and profile protection must agree.")
    salt, nonce = os.urandom(16), os.urandom(12)
    data = dict(format=FORMAT, purpose="backup" if digest else "profile", id=profile.identifier,
                name=profile.name, protected=profile.protected, salt=salt.hex(), nonce=nonce.hex())
    aead = AESGCM(_derive(password, salt))
    data["sealed"] = aead.encrypt(nonce, bytes(key) + digest, _canonical(data)).hex()
    return _canonical(data)


def parse_header(raw: bytes, *, backup: bool = False) -> tuple[Profile, dict]:
    if not 0 < len(raw) <= MAX_HEADER:
        raise ProfileError(_DAMAGED)
    try:
        data = json.loads(raw.decode())
        if (not isinstance(data, dict)
                or data.keys() != {"format", "purpose", "id", "name", "protected", "salt", "nonce", "sealed"}
                or data["format"] != FORMAT or data["purpose"] != ("backup" if backup else "profile")
                or type(data["protected"]) is not bool or display_name(data["name"]) != data["name"]
                or _canonical(data) != raw):
            raise ProfileError(_DAMAGED)
        for field, size in (("salt", 32), ("nonce", 24), ("sealed", 160 if backup else 96)):
            if not re.fullmatch(rf"[0-9a-f]{{{size}}}", data[field]):
                raise ProfileError(_DAMAGED)
        return Profile(validate_id(data["id"]), data["name"], data["protected"]), data
    except (ValueError, TypeError, RecursionError, UnicodeError) as error:
        raise ProfileError(_DAMAGED) from error


def unwrap(raw: bytes, password: str, *, backup: bool = False) -> tuple[Profile, bytes, bytes]:
    _backend()
    profile, data = parse_header(raw, backup=backup)
    failure = "Incorrect password or damaged profile." if not backup else "Incorrect password or damaged backup."
    if bool(password) != profile.protected:
        raise ProfileError(failure)
    payload = bytes.fromhex(data.pop("sealed"))
    aead = AESGCM(_derive(password, bytes.fromhex(data["salt"])))
    try:
        secret = aead.decrypt(bytes.fromhex(data["nonce"]), payload, _canonical(data))
    except InvalidTag:
        raise ProfileError(failure) from None
    return profile, secret[:32], secret[32:]


def private_file(path: Path, *, exists: bool = True) -> None:
    """Never accept an alias for the database, header, or SQLite sidecars."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        if exists:
            raise ProfileError(_DAMAGED) from None
        return
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or path.parent.resolve(strict=True) != path.parent):
        raise ProfileError("Unsafe storage file or link.")


def _configure(connection, key: bytes) -> None:
    connection.execute("PRAGMA cipher_log_level=NONE")
    version = connection.execute("PRAGMA cipher_version").fetchone()
    if not version or not version[0].startswith("4.") or not hasattr(connection, "set_key"):
        raise ProfileError(_BACKEND)
    # sqlite3_key takes a SQLCipher raw 256-bit key. It never enters a SQL
    # statement, command line, environment variable, or trace callback.
    connection.set_key(b"x'" + key.hex().encode("ascii") + b"'")
    connection.execute("PRAGMA cipher_memory_security=ON")
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA trusted_schema=OFF")
    for pragma, expected in (("cipher_use_hmac", "1"), ("cipher_plaintext_header_size", "0"),
                             ("cipher_memory_security", "1"), ("temp_store", "2"),
                             ("trusted_schema", "0"), ("cipher_page_size", "4096")):
        row = connection.execute(f"PRAGMA {pragma}").fetchone()
        if not row or str(row[0]) != expected:
            raise ProfileError(_BACKEND)
    if not connection.execute("PRAGMA cipher_provider").fetchone():
        raise ProfileError(_BACKEND)
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA secure_delete=ON")
    connection.execute("PRAGMA synchronous=FULL")
    connection.row_factory = cipher.Row


class _Handle(cipher.Connection if cipher else object):
    """Count outstanding handles without holding a process-wide database connection."""

    on_closed: Callable | None = None

    def close(self) -> None:
        super().close()
        if self.on_closed is not None:
            callback, self.on_closed = self.on_closed, None
            callback()


def open_database(path: Path | None, key: bytes, *, create: bool = False, memory: str = ""):
    _backend()
    if path is not None:
        if create:
            os.close(os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CREAT | os.O_EXCL, 0o600))
        private_file(path)
        for suffix in ("-wal", "-shm", "-journal"):
            private_file(path.with_name(path.name + suffix), exists=False)
        location = path.as_uri() + "?mode=rw"
    else:
        location = f"file:guest-{validate_id(memory)}?mode=memory&cache=shared"
    connection = cipher.connect(location, uri=True, timeout=5, factory=_Handle)
    try:
        _configure(connection, key)
        if path is not None and not create and path.stat().st_size % 4096:
            raise ProfileError(_DAMAGED)
        return connection
    except BaseException:
        connection.close()
        raise


def validate_database(connection, identifier: str) -> str:
    """Read all authenticated pages before opening history or activating an import."""
    from lynx_core.database import history_schema_version

    history_schema_version(connection)
    if (connection.execute("PRAGMA cipher_integrity_check").fetchone()
            or [row[0] for row in connection.execute("PRAGMA integrity_check")] != ["ok"]
            or connection.execute("PRAGMA foreign_key_check").fetchone()):
        raise ProfileError(_DAMAGED)
    rows = connection.execute("SELECT id, kind FROM lynx_profile").fetchall()
    if (len(rows) != 1 or rows[0][0] != identifier
            or rows[0][1] not in {"personal", "testing", "guest"}):
        raise ProfileError(_DAMAGED)
    return rows[0][1]


def initialize(connection, identifier: str, kind: str) -> None:
    connection.executescript("""
        CREATE TABLE lynx_profile(id TEXT PRIMARY KEY, kind TEXT NOT NULL);
        CREATE TABLE lynx_objects(
            category TEXT NOT NULL, name TEXT NOT NULL, content BLOB NOT NULL,
            PRIMARY KEY(category, name)
        );
        CREATE TABLE lynx_audit(id INTEGER PRIMARY KEY, event BLOB NOT NULL);
    """)
    with connection:
        connection.execute("INSERT INTO lynx_profile VALUES(?,?)", (identifier, kind))


_context: ContextVar[ProfileSession | None] = ContextVar("lynx_profile", default=None)


@dataclass(frozen=True)
class FileAccess:
    reads: bool = True
    writes: bool = True


class ProfileSession:
    """One unlock capability. A worker keeps this exact session even if IDs are reused."""

    def __init__(self, profile: Profile, key: bytes, directory: Path | None, lock_fd: int | None,
                 *, root: Path):
        self.profile = profile
        self.root = root
        # A restore can contain identical collection and passage IDs. Live
        # citation handles belong only to the unlock that issued them.
        self.source_authority = object()
        self.model_alive: Callable[[str, int], bool] | None = None
        self.model_token = ""
        self.directory = directory
        self.path = directory / DATABASE if directory is not None else None
        self._key = bytearray(key)
        self._lock = threading.RLock()
        self._lock_fd = lock_fd
        self._handles = 0
        self._anchor = None
        self._closed = False
        self.permissions = None
        try:
            if directory is None:
                self._anchor = open_database(None, key, memory=profile.identifier)
                initialize(self._anchor, profile.identifier, "guest")
                self.kind = "guest"
            else:
                with closing(self.connect()) as connection:
                    self.kind = validate_database(connection, profile.identifier)
                    if self.kind == "guest":
                        raise ProfileError(_DAMAGED)
            policy = self.read("permissions", "file_access")
            if policy is not None and policy not in (b"00", b"01", b"10", b"11"):
                raise ProfileError(_DAMAGED)
            self.file_access = FileAccess() if policy is None else FileAccess(
                policy[:1] == b"1", policy[1:] == b"1"
            )
        except BaseException:
            self.close()
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def check(self) -> None:
        if self._closed:
            raise ProfileError(_CLOSED)

    def connect(self):
        with self._lock:
            self.check()
            connection = open_database(self.path, self._key, memory=self.profile.identifier)
            self._handles += 1
            connection.on_closed = self._release
            return connection

    def _release(self) -> None:
        with self._lock:
            self._handles -= 1

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._handles:
                raise ProfileError("Waiting for profile storage to close.")
            if self._anchor is not None:
                self._anchor.close()
                self._anchor = None
            self.permissions = None
            self.model_alive = None
            self.model_token = ""
            self._key[:] = bytes(len(self._key))
            self._closed = True
            if self._lock_fd is not None:
                os.close(self._lock_fd)
                self._lock_fd = None

    @contextmanager
    def bound(self) -> Iterator[ProfileSession]:
        self.check()
        token = _context.set(self)
        try:
            yield self
        finally:
            _context.reset(token)

    def contains(self, category: str, name: str) -> bool:
        with closing(self.connect()) as db:
            return db.execute("SELECT 1 FROM lynx_objects WHERE category=? AND name=?",
                              (category, name)).fetchone() is not None

    def read(self, category: str, name: str) -> bytes | None:
        with closing(self.connect()) as db:
            row = db.execute("SELECT content FROM lynx_objects WHERE category=? AND name=?",
                             (category, name)).fetchone()
            return row[0] if row else None

    def put(self, category: str, name: str, contents: bytes, *, replace: bool = False) -> None:
        with closing(self.connect()) as db, db:
            sql = "INSERT INTO lynx_objects VALUES(?,?,?)"
            if replace:
                sql += " ON CONFLICT(category,name) DO UPDATE SET content=excluded.content"
            try:
                db.execute(sql, (category, name, contents))
            except cipher.IntegrityError:
                raise FileExistsError("A private file already exists.") from None

    def set_file_access(self, access: FileAccess) -> None:
        if type(access.reads) is not bool or type(access.writes) is not bool:
            raise ProfileError("Invalid file permissions.")
        self.put("permissions", "file_access", f"{int(access.reads)}{int(access.writes)}".encode(),
                 replace=True)
        self.file_access = access

    def audit(self, event: bytes) -> None:
        self.audit_batch([event])

    def audit_batch(self, events: list[bytes]) -> None:
        try:
            with closing(self.connect()) as db, db:
                db.executemany("INSERT INTO lynx_audit(event) VALUES(?)", ((event,) for event in events))
        except (*DB_ERRORS, ProfileError):
            raise OSError("Private audit unavailable.") from None


def active_session() -> ProfileSession | None:
    session = _context.get()
    if session:
        session.check()
    return session


def session_worker(function: Callable) -> Callable:
    """Qt and Python threads do not inherit the initiating context on Python 3.13."""
    @wraps(function)
    def wrapped(self, *args, **kwargs):
        token = _context.set(self.session)
        try:
            return function(self, *args, **kwargs)
        finally:
            _context.reset(token)
    return wrapped


def protect_process() -> None:
    """Set private file modes and disable Linux process dumps before unlock."""
    import ctypes
    import resource

    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    # PR_SET_DUMPABLE also covers hosts piping core dumps to a crash service.
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0):
        raise ProfileError("Could not disable crash dumps for this process.")
