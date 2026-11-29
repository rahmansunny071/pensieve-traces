"""ConvoMem conversations writer: canonical sessions to ConvoMem-style conversations.

Layout: the ConvoMem dataset (https://huggingface.co/datasets/Salesforce/ConvoMem), as read by
convomem-arena's ``parse_conversation`` / ``parse_filler_file``. A conversation is
``{"id": str, "containsEvidence": bool, "messages": [{"speaker": "User" | "Assistant", "text": str}]}``
and a filler file wraps conversations as ``{"evidence_items": [{"conversations": [...]}]}``.

One session is one conversation (``id`` is the session id), ordered by session start time. Only
user prompts and assistant prose are kept: meta messages, sidechain messages, system messages,
tool results and empty or whitespace-only turns are dropped. With ``tool_activity="summarize"`` each
tool call adds a one-line ``[ran NAME: ARG]`` to its assistant turn; ``"drop"`` omits them.

Session ids must be unique: :func:`check_unique_session_ids` raises
:class:`DuplicateSessionIdError` (a ``ValueError``) for a repeated id, since two conversations with
one id would break the message-ID map. The CLI's ``build convomem`` drops repeats before this point
(first input wins); an API caller must dedupe itself.

The message-ID map ``{conversation id: [canonical message id, ...]}`` is index-aligned with each
conversation's ``messages`` so later Q/A generation (#8) can point evidence at exact messages.

:func:`sessions_to_conversations` and :func:`sessions_to_conversations_with_ids` are pure mappers
and do no redaction; :func:`write_conversations` always goes through
:func:`~pensieve_traces.prepare_for_output`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pensieve_traces.model import Message, Role, Session
from pensieve_traces.redact import Anonymizer, _default_anonymizer, prepare_for_output

__all__ = [
    "CONVERSATIONS_FILE",
    "MESSAGE_IDS_FILE",
    "DuplicateSessionIdError",
    "check_unique_session_ids",
    "sessions_to_conversations",
    "sessions_to_conversations_with_ids",
    "write_conversations",
]

CONVERSATIONS_FILE = "conversations.json"
MESSAGE_IDS_FILE = "conversations.message_ids.json"
_TOOL_MODES = ("summarize", "drop")
_ARG_LIMIT = 80
_SPEAKERS = {Role.USER: "User", Role.ASSISTANT: "Assistant"}


class DuplicateSessionIdError(ValueError):
    """The same session id appears more than once in the input."""


def check_unique_session_ids(sessions: list[Session]) -> None:
    """Raise :class:`DuplicateSessionIdError` if two sessions share an id (up to 3 are named)."""
    seen: set[str] = set()
    repeated: list[str] = []
    for session in sessions:
        if session.id in seen and session.id not in repeated:
            repeated.append(session.id)
        seen.add(session.id)
    if repeated:
        shown = ", ".join(repr(i) for i in repeated[:3])
        more = f" (and {len(repeated) - 3} more)" if len(repeated) > 3 else ""
        raise DuplicateSessionIdError(
            f"duplicate session id(s): {shown}{more}; each session may be passed once"
        )


def _tool_line(name: str, arguments: str) -> str:
    try:
        decoded = json.loads(arguments) if arguments else None
    except ValueError:
        decoded = None
    command = decoded.get("command") if isinstance(decoded, dict) else None
    if isinstance(command, str) and command.strip():
        arg = " ".join(command.split())
        if len(arg) > _ARG_LIMIT:
            arg = arg[: _ARG_LIMIT - 3] + "..."
        return f"[ran {name}: {arg}]"
    return f"[ran {name}]"


def _message_text(msg: Message, tool_activity: str) -> str:
    parts = [msg.text.strip()]
    if tool_activity == "summarize" and msg.role is Role.ASSISTANT:
        parts.extend(_tool_line(c.name, c.arguments) for c in msg.tool_calls)
    return "\n".join(p for p in parts if p)


def sessions_to_conversations_with_ids(
    sessions: list[Session], tool_activity: str = "summarize"
) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
    """Map ``sessions`` to ``(conversations, message_id_map)``. Does not redact.

    Raises :class:`DuplicateSessionIdError` if two sessions share an id.
    """
    check_unique_session_ids(sessions)
    if tool_activity not in _TOOL_MODES:
        raise ValueError(f"tool_activity must be one of {_TOOL_MODES}, not {tool_activity!r}")
    ordered = sorted(sessions, key=lambda s: (s.started_at is None, s.started_at, s.id))
    conversations: list[dict[str, Any]] = []
    id_map: dict[str, list[str]] = {}
    for session in ordered:
        messages: list[dict[str, str]] = []
        ids: list[str] = []
        for msg in session.messages:
            speaker = _SPEAKERS.get(msg.role)
            if speaker is None or msg.is_meta or msg.is_sidechain:
                continue
            text = _message_text(msg, tool_activity)
            if not text:
                continue
            messages.append({"speaker": speaker, "text": text})
            ids.append(msg.id)
        if messages:
            conversations.append(
                {"id": session.id, "containsEvidence": False, "messages": messages}
            )
            id_map[session.id] = ids
    return conversations, id_map


def sessions_to_conversations(
    sessions: list[Session], tool_activity: str = "summarize"
) -> list[dict[str, Any]]:
    """Map ``sessions`` to ConvoMem conversations. Does not redact."""
    return sessions_to_conversations_with_ids(sessions, tool_activity)[0]


def write_conversations(
    sessions: list[Session],
    out_dir: str | os.PathLike[str],
    *,
    tool_activity: str = "summarize",
    redact: bool = True,
    anonymizer: Anonymizer | None = None,
) -> tuple[Path, Path]:
    """Write ``conversations.json`` and ``conversations.message_ids.json`` into ``out_dir``.

    Redacts by default, with ONE anonymizer shared across all sessions so placeholders are
    consistent across conversations. Raises :class:`~pensieve_traces.RedactionUnavailableError`
    if teich is needed but missing, and ``FileExistsError`` if either target exists; in both
    cases nothing is written. The pair is all or nothing: if writing the second file fails, the
    first is not left behind (only files this run created are removed; existing files are never
    touched or replaced). Raises :class:`DuplicateSessionIdError` (before any redaction or
    write) if two sessions share an id. ``out_dir`` must exist.
    """
    check_unique_session_ids(sessions)
    if redact and anonymizer is None:
        anonymizer = _default_anonymizer()
    prepared = [prepare_for_output(s, redact=redact, anonymizer=anonymizer) for s in sessions]
    conversations, id_map = sessions_to_conversations_with_ids(prepared, tool_activity)
    conv_path = Path(out_dir) / CONVERSATIONS_FILE
    ids_path = Path(out_dir) / MESSAGE_IDS_FILE
    for path in (conv_path, ids_path):
        if path.exists():
            raise FileExistsError(f"{path} already exists; remove it or choose another --out")
    payload = {"evidence_items": [{"conversations": conversations}]}
    _write_pair([(conv_path, payload), (ids_path, id_map)])
    return conv_path, ids_path


def _part_path(final: Path) -> Path:
    """A not-yet-existing temporary name next to ``final`` (never a user's file)."""
    n = 0
    while True:
        path = final.with_name(f".{final.name}.{n}.part")
        if not path.exists():
            return path
        n += 1


def _write_json(path: Path, data: Any) -> None:
    # "x" mode: never open a file that already exists.
    with open(path, "x", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def _publish(part: Path, final: Path) -> None:
    """Move ``part`` to ``final`` without ever replacing an existing ``final``."""
    try:
        os.link(part, final)  # fails with FileExistsError if ``final`` exists
    except FileExistsError:
        raise
    except OSError:  # no hard links on this filesystem
        if final.exists():
            raise FileExistsError(f"{final} already exists") from None
        os.replace(part, final)
        return
    part.unlink()


def _write_pair(items: list[tuple[Path, Any]]) -> None:
    """Write every ``(path, data)`` file, all or nothing.

    Each file goes to a temporary ``.part`` name first and only gets its final name once all of
    them were written. If anything fails, only the files this run created are removed, so a file
    that was already in the directory is never deleted or replaced.
    """
    parts: list[tuple[Path, Path]] = []
    published: list[Path] = []
    try:
        for final, data in items:
            part = _part_path(final)
            parts.append((part, final))
            _write_json(part, data)
        for part, final in parts:
            _publish(part, final)
            published.append(final)
    except BaseException:
        for final in published:
            final.unlink(missing_ok=True)
        for part, _ in parts:
            part.unlink(missing_ok=True)
        raise
