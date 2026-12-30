"""
file_tools.py

Read-only filesystem inspection tools for Lynx.

Safety design:
- Lynx can list, read, and search files that the current Linux user can read.
- Lynx does not edit files anywhere on the system.
- The only write operation is creating a NEW file inside the project playground.
- Existing playground files are not overwritten.
- No shell commands are executed.
"""

from __future__ import annotations

import os
import stat
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from lynx_core.model_http import Cancelled, check_cancelled
from lynx_core.permission_manager import (
    PermissionDecision,
    PermissionKind,
    PermissionManager,
    get_permission_manager,
)
from lynx_core.profile_storage import DB_ERRORS
from lynx_core.turn_types import FailureKind


MAX_READ_BYTES = 2_000_000
MAX_TEXT_CHARS = 30_000
MAX_LIST_ENTRIES = 250
MAX_SEARCH_RESULTS = 80
MAX_TEXT_SEARCH_FILE_BYTES = 1_000_000
MAX_WALK_DIRS = 20_000
MAX_ATTACHMENT_BYTES_PER_FILE = 128_000
MAX_ATTACHMENT_CHARS_PER_FILE = 22_000
MAX_ATTACHMENT_CHARS_TOTAL = 22_000


class _FailedOutput(str):
    """Keep the terminal string API while carrying a typed failure to the desktop."""

    kind = FailureKind.INVALID


class _DeniedOutput(_FailedOutput):
    kind = FailureKind.DENIED


@dataclass
class FileToolResult:
    title: str
    content: str
    is_error: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.content, _FailedOutput):
            self.is_error = True

    @property
    def failure(self) -> FailureKind | None:
        if isinstance(self.content, _FailedOutput):
            return self.content.kind
        return FailureKind.INVALID if self.is_error else None


@dataclass
class TextFileReadResult:
    path: Path | None
    content: str = ""
    size_bytes: int = 0
    truncated: bool = False
    had_decode_errors: bool = False
    error: str = ""

    @property
    def is_error(self) -> bool:
        return bool(self.error)


@dataclass
class AttachmentContextResult:
    context: str
    errors: list[str]
    warnings: list[str]
    attached_count: int


def _manager(permission_manager: PermissionManager | None) -> PermissionManager:
    return permission_manager or get_permission_manager()


def _denied_message(decision: PermissionDecision) -> str:
    return _DeniedOutput(f"Refused: {decision.reason}")


def _finish(
    manager: PermissionManager,
    decision: PermissionDecision,
    content: str,
    *,
    status: str = "success",
    detail: str | None = None,
) -> str:
    manager.record_outcome(decision, status=status, detail=detail)
    return content if status == "success" else _FailedOutput(content)


def _human_size(size: int | None) -> str:
    if size is None:
        return "?"
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def _safe_stat(path: Path):
    try:
        return path.stat()
    except OSError:
        return None


def read_regular_file(path: Path, limit: int) -> bytes:
    """Bound the actual read even if the file changes after the initial stat."""
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    parent = os.open("/", flags | os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
            os.close(parent)
            parent = child
        fd = os.open(path.name, flags, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("Only regular files are supported")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise OSError("File exceeds the size limit")
        return data


def read_text_file_content(
    path_text: str,
    *,
    permission_manager: PermissionManager | None = None,
    max_bytes: int = MAX_READ_BYTES,
    max_chars: int = MAX_TEXT_CHARS,
    allow_truncation: bool = True,
    operation: str = "read_file",
) -> TextFileReadResult:
    """Read text through PermissionManager and return structured content."""

    if not path_text.strip().strip('"').strip("'"):
        return TextFileReadResult(path=None, error="No path was provided.")

    manager = _manager(permission_manager)
    decision = manager.check(PermissionKind.READ, path_text, operation)
    if not decision.allowed:
        return TextFileReadResult(
            path=decision.resolved_target,
            error=_denied_message(decision),
        )
    path = decision.resolved_target

    note = manager.private_note(path)
    if note is not None:
        data = manager.session.read("playground", note)
        path = Path("playground") / note
        if data is None or len(data) > max_bytes:
            manager.record_outcome(decision, "failed", "not_found_or_oversized")
            return TextFileReadResult(path=path, error="Private note missing or too large.")
        size = len(data)
    else:
        if not path.exists():
            manager.record_outcome(decision, "failed", "not_found")
            return TextFileReadResult(path=path, error=f"File does not exist: {path}")

        if path.is_dir():
            manager.record_outcome(decision, "failed", "not_a_file")
            return TextFileReadResult(
                path=path,
                error=f"Path is a directory, not a file: {path}",
            )

        stat_result = _safe_stat(path)
        if stat_result is None or not path.is_file():
            manager.record_outcome(decision, "failed", "stat_failed")
            return TextFileReadResult(path=path, error=f"Could not stat file: {path}")

        if stat_result.st_size > max_bytes:
            manager.record_outcome(decision, "failed", "size_limit")
            return TextFileReadResult(
                path=path,
                size_bytes=stat_result.st_size,
                error=(
                    f"Refused to read file larger than {_human_size(max_bytes)}: "
                    f"{path} ({_human_size(stat_result.st_size)})"
                ),
            )

        try:
            data = read_regular_file(path, max_bytes)
        except OSError as error:
            manager.record_outcome(decision, "failed", "read_failed")
            return TextFileReadResult(
                path=path,
                size_bytes=stat_result.st_size,
                error=f"Could not read file {path}: {error}",
            )

        size = stat_result.st_size

    if b"\x00" in data[:4096]:
        manager.record_outcome(decision, "failed", "binary_file")
        return TextFileReadResult(
            path=path,
            size_bytes=size,
            error=f"Refused to display likely-binary file: {path}",
        )

    had_decode_errors = False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        had_decode_errors = True

    truncated = False
    if len(text) > max_chars:
        if not allow_truncation:
            manager.record_outcome(decision, "failed", "character_limit")
            return TextFileReadResult(
                path=path,
                size_bytes=size,
                error=(
                    f"Attachment {path.name} has {len(text):,} characters; "
                    f"maximum allowed is {max_chars:,} characters. Path: {path}"
                ),
            )
        text = text[:max_chars]
        truncated = True

    manager.record_outcome(
        decision,
        "success",
        "decoded_with_replacements" if had_decode_errors else "completed",
    )
    return TextFileReadResult(
        path=path,
        content=text,
        size_bytes=size,
        truncated=truncated,
        had_decode_errors=had_decode_errors,
    )


def read_text_file(
    path_text: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> str:
    result = read_text_file_content(
        path_text,
        permission_manager=permission_manager,
    )
    if result.is_error:
        return result.error if isinstance(result.error, _FailedOutput) else _FailedOutput(result.error)

    path = result.path

    header = (
        f"File read result\n"
        f"Path: {path}\n"
        f"Size: {_human_size(result.size_bytes)}\n"
        f"Truncated: {'yes' if result.truncated else 'no'}\n"
        f"--- file content starts ---\n"
    )
    footer = "\n--- file content ends ---"
    return header + result.content + footer


def load_attachment_context(
    file_paths: list[str],
    *,
    max_file_bytes: int = MAX_ATTACHMENT_BYTES_PER_FILE,
    max_file_chars: int = MAX_ATTACHMENT_CHARS_PER_FILE,
    max_total_chars: int = MAX_ATTACHMENT_CHARS_TOTAL,
    permission_manager: PermissionManager | None = None,
) -> AttachmentContextResult:
    """Read selected text files and build temporary, delimited model context."""

    blocks: list[str] = []
    errors: list[str] = []
    warnings: list[str] = []
    readable_results: list[TextFileReadResult] = []

    for file_path in file_paths:
        check_cancelled()
        result = read_text_file_content(
            file_path,
            permission_manager=permission_manager,
            max_bytes=max_file_bytes,
            max_chars=max_file_chars,
            allow_truncation=False,
            operation="read_attachment",
        )
        if result.is_error:
            errors.append(result.error)
            continue

        readable_results.append(result)

    total_chars = sum(len(result.content) for result in readable_results)
    if total_chars > max_total_chars:
        errors.append(
            f"Selected attachments contain {total_chars:,} characters; maximum "
            f"total allowed is {max_total_chars:,} characters."
        )
        return AttachmentContextResult(
            context="",
            errors=errors,
            warnings=warnings,
            attached_count=0,
        )

    for result in readable_results:
        if result.had_decode_errors:
            warnings.append(
                f"Attached with invalid UTF-8 bytes replaced: {result.path}"
            )
        blocks.append(
            "--- BEGIN ATTACHED FILE ---\n"
            f"Path: {result.path}\n\n"
            f"{result.content}\n"
            "--- END ATTACHED FILE ---"
        )

    return AttachmentContextResult(
        context="\n\n".join(blocks),
        errors=errors,
        warnings=warnings,
        attached_count=len(blocks),
    )


def _private_listing(manager: PermissionManager, decision: PermissionDecision, *,
                     pattern: str = "", query: str = "") -> str | None:
    folder = manager.private_note(decision.resolved_target)
    if folder is None:
        return None
    prefix = "" if folder == "." else folder + "/"
    limit = MAX_SEARCH_RESULTS if pattern or query else MAX_LIST_ENTRIES
    results = []
    with closing(manager.session.connect()) as db:
        rows = db.execute(
            "SELECT name, length(content) FROM lynx_objects WHERE category='playground' "
            "AND substr(name, 1, ?)=? ORDER BY name LIMIT ?", (len(prefix), prefix, MAX_WALK_DIRS),
        )
        for name, size in rows:
            check_cancelled()
            if pattern and pattern not in name.lower():
                continue
            if query:
                if size > MAX_TEXT_SEARCH_FILE_BYTES:
                    continue
                text = db.execute("SELECT content FROM lynx_objects WHERE category='playground' "
                                  "AND name=?", (name,)).fetchone()[0].decode(errors="replace")
                for number, line in enumerate(text.splitlines(), 1):
                    if query in line.lower():
                        results.append(f"playground/{name}:{number}: {line[:240]}")
                        break
            else:
                results.append("playground/" + name)
            if len(results) >= limit:
                break
    return _finish(manager, decision, "\n".join(results) or "No matching private notes.")


def list_directory(
    path_text: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> str:
    if not path_text.strip().strip('"').strip("'"):
        return _FailedOutput("No path was provided.")

    manager = _manager(permission_manager)
    decision = manager.check(PermissionKind.READ, path_text, "list_directory")
    if not decision.allowed:
        return _denied_message(decision)
    path = decision.resolved_target

    if (listing := _private_listing(manager, decision)) is not None:
        return listing
    if not path.exists():
        return _finish(manager, decision, f"Directory does not exist: {path}", status="failed", detail="not_found")

    if not path.is_dir():
        return _finish(manager, decision, f"Path is not a directory: {path}", status="failed", detail="not_a_directory")

    try:
        entries = [item for item in path.iterdir() if manager.is_read_path_permitted(item)]
    except Exception as error:
        return _finish(manager, decision, f"Could not list directory {path}: {error}", status="failed", detail="list_failed")

    def sort_key(item: Path):
        return (not item.is_dir(), item.name.lower())

    entries.sort(key=sort_key)
    shown = entries[:MAX_LIST_ENTRIES]

    lines = [
        "Directory listing",
        f"Path: {path}",
        f"Total entries: {len(entries)}",
        f"Showing: {len(shown)}",
        "--- entries ---",
    ]

    for item in shown:
        stat_result = _safe_stat(item)
        size = _human_size(stat_result.st_size if stat_result else None)
        kind = "DIR " if item.is_dir() else "FILE"
        suffix = "/" if item.is_dir() else ""
        lines.append(f"{kind} {size:>10}  {item.name}{suffix}")

    if len(entries) > len(shown):
        lines.append(f"... {len(entries) - len(shown)} more entries not shown")

    return _finish(manager, decision, "\n".join(lines), detail="completed")


def search_file_names(
    root_text: str,
    pattern: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> str:
    pattern = pattern.strip().lower()

    if not pattern:
        return _FailedOutput("No filename search pattern was provided.")

    manager = _manager(permission_manager)
    decision = manager.check(PermissionKind.READ, root_text, "search_file_names")
    if not decision.allowed:
        return _denied_message(decision)
    root = decision.resolved_target

    if (listing := _private_listing(manager, decision, pattern=pattern)) is not None:
        return listing
    if not root.exists():
        return _finish(manager, decision, f"Search root does not exist: {root}", status="failed", detail="not_found")

    if not root.is_dir():
        return _finish(manager, decision, f"Search root is not a directory: {root}", status="failed", detail="not_a_directory")

    results: list[str] = []
    visited_dirs = 0

    for current_root, dirnames, filenames in os.walk(root, followlinks=False):
        check_cancelled()
        current_path = Path(current_root)
        visited_dirs += 1
        if visited_dirs > MAX_WALK_DIRS:
            results.append(f"Stopped after scanning {MAX_WALK_DIRS} directories.")
            break

        # Prune blocked directories.
        dirnames[:] = [
            dirname for dirname in dirnames
            if manager.is_read_path_permitted(current_path / dirname)
        ]

        permitted_filenames = [
            filename
            for filename in filenames
            if manager.is_read_path_permitted(current_path / filename)
        ]
        for name in dirnames + permitted_filenames:
            if pattern in name.lower():
                results.append(str(current_path / name))
                if len(results) >= MAX_SEARCH_RESULTS:
                    break
        if len(results) >= MAX_SEARCH_RESULTS:
            break

    if not results:
        return _finish(
            manager,
            decision,
            f"No filenames containing {pattern!r} were found under {root}.",
            detail="completed_no_matches",
        )

    return _finish(manager, decision, "\n".join([
        "Filename search result",
        f"Root: {root}",
        f"Pattern: {pattern}",
        f"Results shown: {len(results)}",
        "--- matches ---",
        *results,
    ]), detail="completed")


def search_text_files(
    root_text: str,
    query: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> str:
    query = query.strip()
    query_lower = query.lower()

    if not query:
        return _FailedOutput("No text search query was provided.")

    manager = _manager(permission_manager)
    decision = manager.check(PermissionKind.READ, root_text, "search_text_files")
    if not decision.allowed:
        return _denied_message(decision)
    root = decision.resolved_target

    if (listing := _private_listing(manager, decision, query=query_lower)) is not None:
        return listing
    if not root.exists():
        return _finish(manager, decision, f"Search root does not exist: {root}", status="failed", detail="not_found")

    if not root.is_dir():
        return _finish(manager, decision, f"Search root is not a directory: {root}", status="failed", detail="not_a_directory")

    results: list[str] = []
    visited_dirs = 0
    scanned_files = 0

    for current_root, dirnames, filenames in os.walk(root, followlinks=False):
        check_cancelled()
        current_path = Path(current_root)
        visited_dirs += 1
        if visited_dirs > MAX_WALK_DIRS:
            results.append(f"Stopped after scanning {MAX_WALK_DIRS} directories.")
            break

        dirnames[:] = [
            dirname for dirname in dirnames
            if manager.is_read_path_permitted(current_path / dirname)
        ]

        for filename in filenames:
            check_cancelled()
            file_path = current_path / filename
            if not manager.is_read_path_permitted(file_path) or not file_path.is_file():
                continue
            stat_result = _safe_stat(file_path)
            if stat_result is None or stat_result.st_size > MAX_TEXT_SEARCH_FILE_BYTES:
                continue

            try:
                data = read_regular_file(file_path, MAX_TEXT_SEARCH_FILE_BYTES)
            except OSError:
                continue

            if b"\x00" in data[:4096]:
                continue

            scanned_files += 1
            text = data.decode("utf-8", errors="replace")
            for line_number, line in enumerate(text.splitlines(), start=1):
                if query_lower in line.lower():
                    trimmed = line.strip()
                    if len(trimmed) > 240:
                        trimmed = trimmed[:240] + "..."
                    results.append(f"{file_path}:{line_number}: {trimmed}")
                    break

            if len(results) >= MAX_SEARCH_RESULTS:
                break
        if len(results) >= MAX_SEARCH_RESULTS:
            break

    if not results:
        return _finish(
            manager,
            decision,
            f"No text matches for {query!r} were found under {root}. Scanned files: {scanned_files}.",
            detail="completed_no_matches",
        )

    return _finish(manager, decision, "\n".join([
        "Text search result",
        f"Root: {root}",
        f"Query: {query}",
        f"Scanned text-like files: {scanned_files}",
        f"Results shown: {len(results)}",
        "--- matches ---",
        *results,
    ]), detail="completed")


def _create_playground_file(root: Path, target: Path, content: str) -> None:
    """Create relative to open directory handles. Never follow a replaced link."""
    parts = target.relative_to(root).parts
    if not parts or ".." in parts:
        raise ValueError("Invalid playground filename")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    directory = os.open(root, flags)
    try:
        for part in parts[:-1]:
            try:
                os.mkdir(part, mode=0o700, dir_fd=directory)
            except FileExistsError:
                pass
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        check_cancelled()
        fd = os.open(
            parts[-1], os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600, dir_fd=directory,
        )
        with os.fdopen(fd, "w", encoding="utf-8") as output_file:
            output_file.write(content)
    finally:
        os.close(directory)


def write_playground_file(
    relative_path_text: str,
    content: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> str:
    """
    Create a new text file inside the project playground only.
    This refuses absolute paths, parent-directory escape, and overwriting.
    """

    relative_path_text = relative_path_text.strip().strip('"').strip("'")
    if not relative_path_text:
        return _FailedOutput("No playground filename was provided.")

    manager = _manager(permission_manager)
    decision = manager.check(
        PermissionKind.PLAYGROUND_WRITE,
        relative_path_text,
        "write_playground_file",
    )
    if not decision.allowed:
        return _denied_message(decision)
    target = decision.resolved_target
    note = manager.private_note(target)
    if note is not None:
        target = Path("playground") / note

    if note is None and target.exists():
        return _finish(
            manager,
            decision,
            f"Refused to overwrite existing playground file: {target}",
            status="failed",
            detail="target_exists",
        )

    try:
        if note is not None:
            manager.session.put("playground", note, content.encode())
        else:
            _create_playground_file(manager.playground_dir, target, content)
    except DB_ERRORS:
        return _finish(manager, decision, "Could not create the private note.", status="failed")
    except FileExistsError:
        return _finish(
            manager,
            decision,
            f"Refused to overwrite existing playground file: {target}",
            status="failed",
            detail="target_exists",
        )
    except (OSError, ValueError) as error:
        return _finish(
            manager,
            decision,
            f"Could not write playground file {target}: {error}",
            status="failed",
            detail="write_failed",
        )

    return _finish(manager, decision, "\n".join([
        "Playground file created",
        f"Path: {target}",
        f"Characters written: {len(content)}",
    ]), detail="completed")


def run_file_tool_from_message(
    user_message: str,
    *,
    permission_manager: PermissionManager | None = None,
) -> FileToolResult | None:
    """
    Parse explicit file-tool commands.

    Supported commands:
      read file: /path/to/file
      inspect file: /path/to/file
      list directory: /path/to/directory
      ls: /path/to/directory
      search files: pattern in /path/to/root
      search text: query in /path/to/root
      write playground: relative/path.txt <<< content

    Returns None when the user message is not an explicit file-tool command.
    """

    stripped = user_message.strip()
    lowered = stripped.lower()

    try:
        if lowered.startswith("read file:"):
            path = stripped.split(":", 1)[1].strip()
            return FileToolResult("File read", read_text_file(path, permission_manager=permission_manager))

        if lowered.startswith("inspect file:"):
            path = stripped.split(":", 1)[1].strip()
            return FileToolResult("File read", read_text_file(path, permission_manager=permission_manager))

        if lowered.startswith("list directory:"):
            path = stripped.split(":", 1)[1].strip()
            return FileToolResult("Directory listing", list_directory(path, permission_manager=permission_manager))

        if lowered.startswith("ls:"):
            path = stripped.split(":", 1)[1].strip()
            return FileToolResult("Directory listing", list_directory(path, permission_manager=permission_manager))

        if lowered.startswith("search files:"):
            rest = stripped.split(":", 1)[1].strip()
            marker = " in "
            idx = rest.lower().rfind(marker)
            if idx == -1:
                return FileToolResult(
                    "Filename search error",
                    "Use: search files: pattern in /path/to/root",
                    is_error=True,
                )
            pattern = rest[:idx].strip()
            root = rest[idx + len(marker):].strip()
            return FileToolResult("Filename search", search_file_names(root, pattern, permission_manager=permission_manager))

        if lowered.startswith("search text:"):
            rest = stripped.split(":", 1)[1].strip()
            marker = " in "
            idx = rest.lower().rfind(marker)
            if idx == -1:
                return FileToolResult(
                    "Text search error",
                    "Use: search text: query in /path/to/root",
                    is_error=True,
                )
            query = rest[:idx].strip()
            root = rest[idx + len(marker):].strip()
            return FileToolResult("Text search", search_text_files(root, query, permission_manager=permission_manager))

        if lowered.startswith("write playground:"):
            rest = stripped.split(":", 1)[1].strip()
            marker = "<<<"
            if marker not in rest:
                return FileToolResult(
                    "Playground write error",
                    "Use: write playground: relative/path.txt <<< content to write",
                    is_error=True,
                )
            filename, content = rest.split(marker, 1)
            return FileToolResult(
                "Playground write",
                write_playground_file(filename, content.strip(), permission_manager=permission_manager),
            )

    except Cancelled:
        raise
    except Exception as error:
        return FileToolResult("File tool error", str(error), is_error=True)

    return None
