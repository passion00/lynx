"""
file_tool_router.py

Autonomous filesystem tool router for Lynx.

This module lets the local model decide whether a normal user message needs a
filesystem tool. The router is intentionally limited: the model may only choose
from safe Python functions in file_tools.py. No shell commands are executed.

Security boundary remains in file_tools.py:
- read/list/search only for normal readable files
- /proc, /sys, /dev, /run blocked
- only explicit user commands can create playground files
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from lynx_core.file_tools import (
    FileToolResult,
    list_directory,
    read_text_file,
    run_file_tool_from_message,
    search_file_names,
    search_text_files,
)
from lynx_core.memory_text import fold
from lynx_core.model_http import Cancelled, check_cancelled
from lynx_core.model_response import complete_chat
from lynx_core.paths import PROJECT_ROOT
from lynx_core.permission_manager import PermissionManager
from lynx_core.settings import load_settings

LOGGER = logging.getLogger(__name__)

VALID_ACTIONS = {
    "read_file",
    "list_directory",
    "search_file_names",
    "search_text_files",
}


SYSTEM_PROMPT = """You are Lynx's filesystem tool router.
Your job is to decide whether the user's message requires inspecting local files.
You do not answer the user. You only choose a tool or choose no tool.

Available tools:
1. read_file
   Use when the user asks to read, open, inspect, view, analyze, summarize, or check a specific file.
   Required field: path

2. list_directory
   Use when the user asks what files are in a folder, wants to browse a directory, or asks to inspect a folder.
   Required field: path

3. search_file_names
   Use when the user asks to find files/folders by name.
   Required fields: root, pattern

4. search_text_files
   Use when the user asks to search inside files for text/code/terms.
   Required fields: root, query

Rules:
- You cannot write or create files. For write requests return use_tool=false.
- If the user is asking a normal knowledge/conversation question, return use_tool=false.
- If the user asks about local files, folders, code files, logs, documents, downloads, desktop, home folder, project folder, or filesystem contents, return use_tool=true.
- Prefer the user's home directory "~" when they say "my files", "my computer", or "my PC" without a more specific path.
- Prefer PROJECT_DIRECTORY when the user says "Lynx project" or "project files".
- Prefer "~/Downloads" for downloads, "~/Documents" for documents, and "~/Desktop" for desktop.
- Do not select "/" or guess paths. Return use_tool=false when unclear.
- For broad requests like "inspect my folder", start with list_directory. Do not recursively scan unless the user asks to search/find.
- Do not invent exact filenames. If the file is not specified, use list_directory or search_file_names instead of read_file.
- Return exactly one JSON object and no other text.

JSON formats:
{"use_tool": false, "reason": "short reason"}
{"use_tool": true, "action": "read_file", "path": "~/example.txt", "reason": "short reason"}
{"use_tool": true, "action": "list_directory", "path": "~/Documents", "reason": "short reason"}
{"use_tool": true, "action": "search_file_names", "root": "~", "pattern": "invoice", "reason": "short reason"}
{"use_tool": true, "action": "search_text_files", "root": PROJECT_DIRECTORY, "query": "Qwen", "reason": "short reason"}
"""


EXAMPLES = [
    (
        "Can you look at my Documents folder and tell me what is there?",
        {
            "use_tool": True,
            "action": "list_directory",
            "path": "~/Documents",
            "reason": "user asks to inspect a folder",
        },
    ),
    (
        "Open my bashrc and explain it.",
        {
            "use_tool": True,
            "action": "read_file",
            "path": "~/.bashrc",
            "reason": "user asks to read a specific file",
        },
    ),
    (
        "Find files named lynx on my computer.",
        {
            "use_tool": True,
            "action": "search_file_names",
            "root": "~",
            "pattern": "lynx",
            "reason": "user asks to find files by name",
        },
    ),
    (
        "Search my Lynx project for Qwen.",
        {
            "use_tool": True,
            "action": "search_text_files",
            "root": str(PROJECT_ROOT),
            "query": "Qwen",
            "reason": "user asks to search inside project files",
        },
    ),
    (
        "What is the capital of France?",
        {"use_tool": False, "reason": "general knowledge question"},
    ),
]


_FILE_NOUN = re.compile(
    r"\b(files?|folders?|director(?:y|ies)|filesystem|downloads?|documents?|desktop|"
    r"playground|bashrc|logs?|my (?:computer|pc|home)|lynx project|dosya\w*|"
    r"klasor\w*|dizin\w*|masaustu\w*|belgeler\w*|indirilenler\w*)\b"
)
_FILE_VERB = re.compile(
    r"\b(read|show|browse|open|list|inspect|look|view|analy[zs]e|summari[zs]e|"
    r"check|explain|find|search|scan|save|export|write|create|contents?|inside|"
    r"what(?:'s| is| are)? (?:files|in|on|inside)|oku|ac|incele|goster|listele|ara|bul|"
    r"kaydet|olustur|yaz|ne var|ozetle)\b"
)
_LOCAL_PATH = re.compile(r"(?:^|[\s\"'])(?:~?/|\.\.?/)\S*")
_FILE_NAME = re.compile(r"\b[\w-]+\.[a-z][a-z0-9]{0,9}\b")
_ATTACHED = re.compile(r"\b(?:attached|attachments?|ekli|ekteki|yukledigim)\b")


def likely_file_request(user_message: str) -> bool:
    """Gate the expensive router. Explicit command parsing is independent of this."""
    text = fold(user_message.strip()).replace("’", "'")
    if not _FILE_VERB.search(text):
        return False
    if _LOCAL_PATH.search(text):
        return True
    if text.startswith(("how do i ", "how can i ", "how to ", "what is a ", "what is an ")):
        return False
    return bool(_FILE_NOUN.search(text) or _FILE_NAME.search(text))


def _extract_json_object(text: str) -> dict[str, Any] | None:
    def unique(pairs: list[tuple[str, object]]) -> dict:
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError
        return result

    if not isinstance(text, str) or len(text) > 2048:
        return None
    try:
        data = json.loads(text, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _normalize_plan(plan: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(plan, dict) or type(plan.get("use_tool")) is not bool:
        return None
    reason = plan.get("reason", "")
    if not isinstance(reason, str) or len(reason) > 512:
        return None
    if not plan["use_tool"]:
        return {"use_tool": False} if set(plan) <= {"use_tool", "reason"} else None
    action = plan.get("action")
    if not isinstance(action, str) or action not in VALID_ACTIONS:
        return None
    fields = {
        "search_file_names": {"root", "pattern"},
        "search_text_files": {"root", "query"},
    }.get(action, {"path"})
    if set(plan) - {"use_tool", "action", "reason"} != fields:
        return None
    result = {"use_tool": True, "action": action}
    for key in fields:
        value = plan[key]
        if (not isinstance(value, str) or not value.isprintable() or not value.strip()
                or len(value) > (512 if key in {"path", "root"} else 256)):
            return None
        result[key] = value.strip()
    return result


def _requested_location(plan: dict[str, Any], user_message: str) -> bool:
    """Only resolve literal user locations or the existing, named folder shortcuts."""
    location = plan.get("path") or plan["root"]
    if ".." in Path(location).parts or "\\" in location:
        return False
    target = plan.get("query") or plan.get("pattern")
    if target and fold(target) not in fold(user_message):
        return False
    if location == "/":
        return False  # The explicit commands still support a literal root.
    if re.search(r"(?:^|[\s\"'])" + re.escape(location) + r"(?=$|[\s\"'?!]|[.,]($|\s))",
                 user_message):
        return True
    text = fold(user_message)
    if plan["action"] == "read_file":
        # Resolve "my note.txt" to ~/note.txt, never a model-selected subfolder.
        if location.startswith("~/") and "/" not in location[2:]:
            name = location[2:]
            if name == ".bashrc":
                return bool(re.search(r"\bbashrc\b", text))
            return bool(_FILE_NAME.fullmatch(name.lower()) and re.search(
                r"(?<![\w./-])" + re.escape(name) + r"(?=$|[\s\"'?!]|[.,]($|\s))", user_message,
            ))
        return False
    locations = {
        "~": r"\b(my (?:files|computer|pc|home|folder)|home directory|dosyalarim\w*|ev dizin\w*)\b",
        "~/Desktop": r"\b(desktop|masaustu\w*)\b",
        "~/Downloads": r"\b(downloads?|indirilenler\w*)\b",
        "~/Documents": r"\b(documents|belgeler\w*)\b",
        str(PROJECT_ROOT): r"\b(lynx project|project files|lynx proje\w*)\b",
    }
    return location in locations and bool(re.search(locations[location], text))


def decide_file_tool(user_message: str) -> dict[str, Any] | None:
    """
    Ask the local model whether a filesystem tool should be used.
    Returns a normalized plan dict, or None if routing failed.
    """

    stripped = user_message.strip()
    if not stripped:
        return {"use_tool": False, "reason": "empty message"}

    settings = load_settings()

    examples_text = "\n".join(
        f"User: {prompt}\nJSON: {json.dumps(result, ensure_ascii=False)}"
        for prompt, result in EXAMPLES
    )

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT.replace(
                "PROJECT_DIRECTORY", json.dumps(str(PROJECT_ROOT), ensure_ascii=False)
            ),
        },
        {
            "role": "user",
            "content": f"Examples:\n{examples_text}\n\nCurrent user message:\n{stripped}\n\nReturn JSON now:",
        },
    ]

    payload = {
        "model": settings.model_name,
        "messages": messages,
        "temperature": 0.0,
        "max_tokens": 192,
    }

    try:
        raw = complete_chat(settings, payload)
        parsed = _extract_json_object(raw)
        return _normalize_plan(parsed) if parsed is not None else None
    except Cancelled:
        raise
    except Exception as error:
        LOGGER.warning("File routing failed (%s)", type(error).__name__)
        return None


def execute_file_tool_plan(
    plan: dict[str, Any],
    *,
    permission_manager: PermissionManager | None = None,
) -> FileToolResult | None:
    """Execute a normalized tool plan using only safe file_tools.py functions."""

    plan = _normalize_plan(plan)
    if not plan or not plan.get("use_tool"):
        return None

    action = plan.get("action")

    try:
        if action == "read_file":
            path = str(plan["path"])
            return FileToolResult(
                f"Autonomous file read: {path}",
                read_text_file(path, permission_manager=permission_manager),
            )

        if action == "list_directory":
            path = str(plan["path"])
            return FileToolResult(
                f"Autonomous directory listing: {path}",
                list_directory(path, permission_manager=permission_manager),
            )

        if action == "search_file_names":
            root = str(plan["root"])
            pattern = str(plan["pattern"])
            return FileToolResult(
                f"Autonomous filename search: {pattern}",
                search_file_names(root, pattern, permission_manager=permission_manager),
            )

        if action == "search_text_files":
            root = str(plan["root"])
            query = str(plan["query"])
            return FileToolResult(
                f"Autonomous text search: {query}",
                search_text_files(root, query, permission_manager=permission_manager),
            )

    except Cancelled:
        raise
    except Exception as error:
        return FileToolResult("Autonomous file tool error", str(error), is_error=True)

    return FileToolResult(
        "Autonomous file tool error", f"Unknown action: {action}", is_error=True
    )


def run_autonomous_file_tool(
    user_message: str,
    *,
    permission_manager: PermissionManager | None = None,
    has_attachments: bool = False,
) -> FileToolResult | None:
    """
    Run file tools autonomously.

    Explicit commands always work. Only route likely local file requests.
    """

    explicit_result = run_file_tool_from_message(
        user_message,
        permission_manager=permission_manager,
    )
    if explicit_result is not None:
        return explicit_result

    if (
        has_attachments
        and _ATTACHED.search(fold(user_message))
        and not _LOCAL_PATH.search(user_message)
    ):
        return None
    if not likely_file_request(user_message):
        return None
    plan = decide_file_tool(user_message)
    check_cancelled()
    plan = _normalize_plan(plan)
    if not plan or not plan["use_tool"] or not _requested_location(plan, user_message):
        return None
    return execute_file_tool_plan(plan, permission_manager=permission_manager)
