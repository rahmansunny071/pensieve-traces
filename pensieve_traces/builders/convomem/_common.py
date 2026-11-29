"""Helpers shared by the ConvoMem builder steps: tolerant reply parsing and the reply cache.

``extract.py`` (candidate facts) and ``items.py`` (evidence items) both use them, so the parsing
rules and the cache format are defined once. Moved here unchanged from ``extract.py``; cache keys
and :data:`CACHE_FORMAT_VERSION` are the same as before.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

CACHE_FORMAT_VERSION = 1
_CACHE_NAME = re.compile(r"^[0-9a-f]{64}\.json$")
_THINK = re.compile(r"\A\s*<think>.*?</think>", re.DOTALL)
_MAX_SCAN_FAILURES = 500
_FENCE = re.compile(r"\A\s*```[A-Za-z0-9_-]*\s*\n(.*?)\n?\s*```\s*\Z", re.DOTALL)


def strip_think(reply: str) -> str:
    """Drop one leading ``<think>...</think>`` block and surrounding whitespace."""
    return _THINK.sub("", reply, count=1).strip()


def _as_list(data: Any) -> list[Any] | None:
    """A list as is, or the list in a one-key object whose value is a list; else ``None``."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and len(data) == 1:
        (value,) = data.values()
        if isinstance(value, list):
            return value
    return None


def _last_list_in(text: str) -> list[Any] | None:
    """The last JSON list (or one-list object) embedded in ``text``, or ``None``.

    Tries ``json.JSONDecoder().raw_decode`` at each ``[`` or ``{``. A value that decodes is skipped
    as a whole, so a list nested in a larger value is never taken on its own. Later values win,
    because models sometimes repeat the prompt's example before their answer.

    Every caller expects a list of objects, so only an empty list or a list whose items are all
    objects counts. That rejects prose such as ``see [1]`` and fragments of a reply that was cut
    off (``[{"indices": [0]}, {"indices": [5]}, {"ind`` must not parse to ``[5]``). After
    ``_MAX_SCAN_FAILURES`` positions that do not decode, the scan gives up (each failed decode is
    costly on long text).
    """
    decoder = json.JSONDecoder()
    found: list[Any] | None = None
    failures = 0
    i = 0
    while i < len(text) and failures < _MAX_SCAN_FAILURES:
        if text[i] not in "[{":
            i += 1
            continue
        try:
            value, end = decoder.raw_decode(text, i)
        except (ValueError, RecursionError):
            failures += 1
            i += 1
            continue
        candidate = _as_list(value)
        if candidate is not None and all(isinstance(x, dict) for x in candidate):
            found = candidate
        i = end
    return found


def parse_reply(reply: str) -> list[Any]:
    """Tolerant parse of a model reply into a list.

    Drops a leading ``<think>`` block and one code fence, then:

    * a reply that is JSON is accepted as a list, or as an object whose only value is a list;
      any other JSON raises ``TypeError``;
    * a reply that is not JSON, because the model wrapped it in prose, yields the *last* JSON list
      of objects (or one-list object) found inside it, including one in a fenced code block. If
      there is none, the original ``json.JSONDecodeError`` (a ``ValueError``) is raised.

    A reply nested too deeply to parse is a ``ValueError``. Pure-JSON replies parse exactly as
    before.
    """
    text = strip_think(reply)
    fence = _FENCE.match(text)
    if fence:
        text = fence.group(1).strip()
    try:
        data = json.loads(text)
    except RecursionError as exc:  # a crafted, deeply nested reply
        raise ValueError("reply is nested too deeply") from exc
    except ValueError:
        found = _last_list_in(text)
        if found is None:
            raise
        return found
    found = _as_list(data)
    if found is None:
        raise TypeError("reply is not a list or a single-list object")
    return found


def parse_object_reply(reply: str, keys: set[str]) -> dict[str, Any] | None:
    """A JSON object that has all of ``keys``: the whole reply, or the last such object in it.

    For steps whose reply is one object where the shared :func:`parse_reply` expects a list. Same
    cleaning as ``parse_reply`` (leading ``<think>``, one whole-reply fence); ``None`` if the reply
    holds no such object.
    """
    text = strip_think(reply)
    fence = _FENCE.match(text)
    if fence:
        text = fence.group(1).strip()
    decoder = json.JSONDecoder()
    found: dict[str, Any] | None = None
    failures = 0
    i = 0
    while i < len(text) and failures < _MAX_SCAN_FAILURES:
        if text[i] != "{":
            i += 1
            continue
        try:
            value, end = decoder.raw_decode(text, i)
        except (ValueError, RecursionError):
            failures += 1
            i += 1
            continue
        if isinstance(value, dict) and keys <= value.keys():
            found = value
        i = end
    return found


def open_cache_dir(cache_dir: str | os.PathLike[str] | None) -> Path | None:
    """Create the cache directory if needed; ``NotADirectoryError`` if the path is a file."""
    if cache_dir is None:
        return None
    cache = Path(cache_dir)
    if cache.exists() and not cache.is_dir():
        raise NotADirectoryError(f"cache path is not a directory: {cache}")
    cache.mkdir(parents=True, exist_ok=True)
    return cache


def cache_path(cache_dir: Path, messages: list[dict[str, str]], model: str) -> Path:
    blob = json.dumps(
        {"v": CACHE_FORMAT_VERSION, "model": model, "messages": messages}, sort_keys=True
    )
    return cache_dir / f"{hashlib.sha256(blob.encode()).hexdigest()}.json"


def cache_read(path: Path) -> list[Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):  # unreadable, corrupt or deeply nested: a miss
        return None
    if isinstance(data, dict) and data.get("version") == CACHE_FORMAT_VERSION:
        reply = data.get("reply")
        if isinstance(reply, list):
            return reply
    return None


def cache_write(path: Path, reply: list[Any]) -> None:
    assert _CACHE_NAME.match(path.name)
    payload = json.dumps({"version": CACHE_FORMAT_VERSION, "reply": reply})
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
