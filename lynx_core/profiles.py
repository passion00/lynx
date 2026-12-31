"""Local profile catalog and authenticated, staged lifecycle operations on Linux."""

from __future__ import annotations

import fcntl
import os
import re
import tempfile
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import replace
from functools import wraps
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from lynx_core.paths import DATA_DIR
from lynx_core.profile_backup import (
    archive_path, atomic_move, read_backup, snapshot, storage_stamp, sync_directory, write_backup,
)
from lynx_core.profile_storage import (
    DATABASE, DB_ERRORS, HEADER, MAX_HEADER, Profile, ProfileError, ProfileSession, display_name,
    in_profile_storage, initialize, name_key, open_database, parse_header, private_file, unwrap,
    validate_database, validate_id, wrap,
)

if TYPE_CHECKING:
    from lynx_core.legacy_profile import LegacyInventory, Migration


def _guard(operation: Callable) -> Callable:
    @wraps(operation)
    def safe(*args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except ProfileError:
            raise
        except (*DB_ERRORS, OSError, ValueError, TypeError, RuntimeError, OverflowError):
            raise ProfileError("Storage operation failed. Check space, permissions and data integrity.") from None
    return safe


def _lock(directory: Path) -> int:
    descriptor = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor
    except BlockingIOError:
        os.close(descriptor)
        raise ProfileError("This profile is busy. Close other Lynx sessions and retry.") from None
    except BaseException:
        os.close(descriptor)
        raise


class _RollbackFailed(ProfileError):
    """The old directory may now be under the staging name."""


@contextmanager
def _staging_directory(parent: Path) -> Iterator[Path]:
    temporary = tempfile.TemporaryDirectory(prefix=".stage-", dir=parent, delete=False)
    retain = False
    try:
        yield Path(temporary.name)
    except _RollbackFailed:
        # An exchange puts the original under the staging name. If the
        # reverse exchange also failed, preserve both copies for recovery.
        retain = True
        raise
    finally:
        if not retain:
            temporary.cleanup()


def _activate(stage: Path, destination: Path, *, replacing: bool,
              validate: Callable[[], None] | None = None) -> None:
    """Linux renameat2 exchanges whole directories or requires a new destination."""
    atomic_move(stage, destination, exchange=replacing)
    try:
        sync_directory(destination.parent)
        if validate:
            validate()
    except BaseException:
        # Roll back a failed durability check while the catalog is locked.
        try:
            atomic_move(destination, stage, exchange=replacing)
        except OSError:
            raise _RollbackFailed(
                "Activation interrupted. Keep both directories and check the profile before retrying."
            ) from None
        raise


def _check_archive(path: Path, expected: tuple[int, ...]) -> None:
    if storage_stamp(path) != expected:
        raise ProfileError("The migration archive changed. Keep the originals and verify the backup.")


def _read_header(directory: Path) -> bytes:
    path = directory / HEADER
    private_file(path)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        raw = stream.read(MAX_HEADER + 1)
    if parse_header(raw)[0].identifier != directory.name:
        raise ProfileError("Profile identification mismatch.")
    return raw


class ProfileStore:
    """Catalog reads never open a vault. No profile is selected by default."""

    def __init__(self, root: Path = DATA_DIR):
        self.root = root.expanduser().absolute()
        self.directory = self.root / "profiles"
        self.damaged = 0

    def _prepare(self) -> None:
        if (".." in self.root.parts or self.root.resolve() != self.root or self.directory.is_symlink()
                or in_profile_storage(self.root)):
            raise ProfileError("Select a local profile root without symbolic links or traversal.")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.directory.stat().st_uid != os.getuid() or self.directory.stat().st_mode & 0o077:
            raise ProfileError("The profile directory must be private to this user (mode 700).")

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        self._prepare()
        fd = _lock(self.directory)
        try:
            yield
        finally:
            os.close(fd)

    @_guard
    def list_profiles(self) -> list[Profile]:
        self._prepare()
        profiles = []
        self.damaged = 0
        for item in self.directory.iterdir():
            if not re.fullmatch("[0-9a-f]{32}", item.name):
                continue
            try:
                profiles.append(parse_header(_read_header(item))[0])
            except (ProfileError, OSError):
                self.damaged += 1
        return sorted(profiles, key=lambda p: name_key(p.name))

    def _unique(self, name: str, ignore: str = "") -> str:
        name = display_name(name)
        if any(name_key(profile.name) == name_key(name) and profile.identifier != ignore
               for profile in self.list_profiles()):
            raise ProfileError("That profile name is already in use.")
        return name

    @_guard
    def unlock(self, identifier: str, password: str = "") -> ProfileSession:
        self._prepare()
        directory = self.directory / validate_id(identifier)
        fd = _lock(directory)
        try:
            profile, key, _ = unwrap(_read_header(directory), password)
            if any(p.name not in {HEADER, DATABASE, DATABASE + "-journal", DATABASE + "-wal",
                                  DATABASE + "-shm"} for p in directory.iterdir()):
                raise ProfileError("Unexpected files in profile storage. Keep a copy and check the folder.")
            if os.stat(directory).st_ino != os.fstat(fd).st_ino:
                raise ProfileError("The selected profile changed. Select it again.")
        except BaseException:
            os.close(fd)
            raise
        return ProfileSession(profile, key, directory, fd, root=self.root)

    @_guard
    def guest(self) -> ProfileSession:
        return ProfileSession(Profile(uuid4().hex, "Guest", False), os.urandom(32), None, None, root=self.root)

    def _migration_backup(self, db, profile: Profile, password: str, legacy: Migration) -> Callable[[], None]:
        backups = self.root / "backups"
        if backups.is_symlink():
            raise ProfileError("The backup directory cannot be a link.")
        backups.mkdir(mode=0o700, exist_ok=True)
        backup = backups / f"legacy-{profile.identifier}.lynx"
        with tempfile.TemporaryDirectory(prefix=".migration-", dir=backups) as temp:
            candidate = Path(temp) / "archive.lynx"
            write_backup(db, profile, password, candidate, legacy_snapshots=legacy.snapshots)
            checked = storage_stamp(candidate)
            with read_backup(candidate, password, self.directory) as (identity, verified):
                if identity != profile:
                    raise ProfileError("Migration archive identity mismatch.")
                legacy.verify(verified, archive=True)
                legacy.verify(db)
            legacy.check()
            _check_archive(candidate, checked)
            atomic_move(candidate, backup)
            sync_directory(backups)
            published = storage_stamp(backup)
            if published[:4] != checked[:4]:  # A rename may change ctime.
                raise ProfileError("Migration archive publication failed. Keep the originals.")

        def validate() -> None:
            legacy.check()
            _check_archive(backup, published)

        return validate

    def _stage(self, profile: Profile, password: str, *, kind: str = "personal",
               source=None, replacing: bool = False, legacy: Migration | None = None) -> Profile:
        from lynx_core.private_sources import initialize_source_bindings

        key = os.urandom(32)
        header = wrap(profile, password, key)
        destination = self.directory / profile.identifier
        check_migration = None
        with _staging_directory(self.directory) as stage:
            path = stage / DATABASE
            with closing(open_database(path, key, create=True)) as db:
                if source is None:
                    initialize(db, profile.identifier, kind)
                    if legacy:
                        from lynx_core.legacy_profile import import_legacy

                        import_legacy(legacy, db)
                    else:
                        with db:
                            initialize_source_bindings(db)
                else:
                    snapshot(source, db)
                    with db:
                        db.execute("UPDATE lynx_profile SET id=?", (profile.identifier,))
                        if not replacing:
                            initialize_source_bindings(db)
                            db.execute("DELETE FROM lynx_objects "
                                       "WHERE category IN ('legacy_cleanup','legacy_snapshot','legacy_archive')")
                db.execute("PRAGMA journal_mode=DELETE")
            vault_stamp = storage_stamp(path)
            with closing(open_database(path, key)) as db:
                validate_database(db, profile.identifier)
                if legacy:
                    check_migration = self._migration_backup(db, profile, password, legacy)
            with os.fdopen(os.open(stage / HEADER, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
                stream.write(header)
                stream.flush()
                os.fsync(stream.fileno())
            header_stamp = storage_stamp(stage / HEADER)
            written = (stage / HEADER).read_bytes()
            if written != header or unwrap(written, password)[1] != key:
                raise ProfileError("Could not verify profile protection.")
            sync_directory(stage)

            def validate(folder: Path) -> None:
                if check_migration:
                    check_migration()
                if (storage_stamp(folder / DATABASE) != vault_stamp
                        or storage_stamp(folder / HEADER) != header_stamp
                        or {entry.name for entry in folder.iterdir()} != {DATABASE, HEADER}):
                    raise ProfileError("Profile files changed during activation. Keep the originals.")

            # Lock the new directory inode across the rename and durability
            # check. No second process may unlock a candidate still subject to rollback.
            new_lock = _lock(stage)
            try:
                validate(stage)
                _activate(stage, destination, replacing=replacing, validate=lambda: validate(destination))
            finally:
                os.close(new_lock)
        return profile

    @_guard
    def create(self, name: str, password: str = "", *, testing: bool = False) -> Profile:
        with self._exclusive():
            profile = Profile(uuid4().hex, self._unique(name), bool(password))
            return self._stage(profile, password, kind="testing" if testing else "personal")

    @_guard
    def rename(self, identifier: str, password: str, name: str) -> Profile:
        with self._exclusive(), closing(self.unlock(identifier, password)) as session:
            profile = replace(session.profile, name=self._unique(name, identifier))
            with closing(session.connect()) as db:
                return self._stage(profile, password, source=db, replacing=True)

    @_guard
    def change_password(self, identifier: str, password: str, new_password: str) -> Profile:
        if not new_password:
            raise ProfileError("Choose a nonempty new password. Password protection cannot be removed.")
        with self._exclusive(), closing(self.unlock(identifier, password)) as session:
            profile = replace(session.profile, protected=True)
            with closing(session.connect()) as db:
                # Rotate the data key as well. A copied old header cannot
                # unlock the new database, even after setting a first password.
                return self._stage(profile, new_password, source=db, replacing=True)

    @_guard
    def reset_testing(self, identifier: str, password: str, *, confirmed: bool) -> Profile:
        if confirmed is not True:
            raise ProfileError("Confirm the Testing profile reset first.")
        with self._exclusive(), closing(self.unlock(identifier, password)) as session:
            if session.kind != "testing":
                raise ProfileError("Only a designated Testing profile can be reset.")
            return self._stage(session.profile, password, kind="testing", replacing=True)

    @_guard
    def authenticate(self, session: ProfileSession, password: str) -> None:
        session.check()
        if session.directory != self.directory / session.profile.identifier:
            raise ProfileError("Select a persistent profile first.")
        profile, key, _ = unwrap(_read_header(session.directory), password)
        if profile != session.profile:
            raise ProfileError("Profile metadata changed. Lock and select it again.")
        with closing(open_database(session.path, key)) as db:
            validate_database(db, profile.identifier)

    @_guard
    def backup(self, session: ProfileSession, password: str, destination: Path) -> None:
        self.authenticate(session, password)
        target = archive_path(destination, self.root)
        with closing(session.connect()) as db:
            write_backup(db, session.profile, password, target)

    @_guard
    def restore(self, path: Path, password: str, name: str) -> Profile:
        with self._exclusive():
            new_name = self._unique(name)
            with read_backup(archive_path(path, self.root), password, self.directory) as (old, source):
                profile = Profile(uuid4().hex, new_name, old.protected)
                return self._stage(profile, password, source=source)

    @_guard
    def has_legacy(self) -> bool:
        from lynx_core.legacy_profile import legacy_present

        return not self.list_profiles() and not self.damaged and legacy_present(self.root)

    @_guard
    def legacy_inventory(self, *, project_root: Path | None = None) -> LegacyInventory:
        from lynx_core.legacy_profile import legacy_inventory

        if not self.has_legacy():
            raise ProfileError("Adoption is available only for the first profile on a legacy installation.")
        return legacy_inventory(self.root, project_root)

    @_guard
    def adopt(self, name: str, password: str = "", *, inventory: LegacyInventory | None = None,
              playground: Path | None = None, project_root: Path | None = None,
              allow_missing_notes: bool = False, omit_playground: bool = False) -> Profile:
        from lynx_core.legacy_profile import prepare_legacy

        with self._exclusive():
            if not self.has_legacy():
                raise ProfileError("Adoption is available only for the first profile on a legacy installation.")
            profile = Profile(uuid4().hex, self._unique(name), bool(password))
            review = inventory or self.legacy_inventory(project_root=project_root)
            if project_root is not None and review.project_root != project_root:
                raise ProfileError("Review the changed project location before adoption.")
            if omit_playground and (inventory is None or omit_playground is not True):
                raise ProfileError("Review the inventory before leaving out playground files.")
            with prepare_legacy(self.root, review, playground, omit_playground=omit_playground,
                                allow_missing_notes=inventory is not None and allow_missing_notes) as migration:
                return self._stage(profile, password, legacy=migration)

    @_guard
    def cleanup_legacy(self, session: ProfileSession, password: str, *, confirmed: bool,
                       backup_password: str | None = None, project_root: Path | None = None) -> None:
        from lynx_core.legacy_profile import cleanup_legacy

        if confirmed is not True:
            raise ProfileError("Confirm deletion of verified legacy originals first.")
        self.authenticate(session, password)
        backup = self.root / "backups" / f"legacy-{session.profile.identifier}.lynx"
        original_password = password if backup_password is None else backup_password
        with self._exclusive():
            checked = storage_stamp(backup)
            with read_backup(backup, original_password, self.directory) as (old, verified):
                if old.identifier != session.profile.identifier:
                    raise ProfileError("The migration backup does not match.")
                cleanup_legacy(self.root, session, verified, project_root=project_root,
                               check_backup=lambda: _check_archive(backup, checked))
