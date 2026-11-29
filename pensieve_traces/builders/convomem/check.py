"""Structure check for a generated ConvoMem dataset (``pensieve-traces check-convomem``).

Checks the layout convomem-arena reads (``EVIDENCE_ROOT``, ``FILLER_ROOT``, ``CATEGORIES`` and
their evidence counts; ``<N>_evidence`` folders without a leading zero) and the keys
``parse_evidence_file`` and ``parse_filler_file`` read: ``evidence_items``, ``conversations``,
each conversation's ``messages`` and each message's ``speaker`` and ``text``. It also mirrors
convomem-arena's ``evidence_speaker_mismatch`` (an evidence's speaker must be a speaker of a
message with its text) and ``grading``, the optional per-item key (``"rubric"`` or ``"exact"``). Its distinct-conversations rule is this repo's own, stricter than convomem-arena's
``check_structure`` (which compares the evidence count with the number of conversations marked
``containsEvidence``): here each evidence text must also be found in a different marked
conversation. Content checks (answer grounding, duplicates, filler contamination by words) stay
in convomem-arena's data check.

Reads only the dataset directory and writes nothing. Content problems are returned as
:class:`Problem` values, never raised. Problems name files, item indexes and reasons, never
message text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pensieve_traces.builders.convomem.dataset import EVIDENCE_ROOT, FILLER_ROOT
from pensieve_traces.builders.convomem.items import CATEGORIES, GRADINGS

__all__ = ["Problem", "check_dataset", "summarize"]

_COUNT_DIR = re.compile(r"([0-9]+)_evidence")
_FOLDER_TO_CATEGORY = {folder: cat for cat, (folder, _) in CATEGORIES.items()}


@dataclass(frozen=True)
class Problem:
    """One structural problem. ``file`` is relative to the dataset directory; ``item`` is the
    0-based index in the file's ``evidence_items`` (None when the problem is about the file)."""

    file: str
    item: int | None
    reason: str

    def __str__(self) -> str:
        where = self.file if self.item is None else f"{self.file}[item {self.item}]"
        return f"{where}: {self.reason}"


def _load(path: Path, rel: str, problems: list[Problem]) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except RecursionError:
        problems.append(Problem(rel, None, "JSON nested too deeply"))
        return None
    except (OSError, ValueError) as exc:  # UnicodeDecodeError is a ValueError
        reason = "not valid JSON" if isinstance(exc, ValueError) else f"unreadable: {exc.strerror}"
        problems.append(Problem(rel, None, reason))
        return None


def _conversations(item: dict[str, Any]) -> list[dict[str, Any]]:
    convs = item.get("conversations")
    return [c for c in convs if isinstance(c, dict)] if isinstance(convs, list) else []


def _message_texts(conv: dict[str, Any]) -> set[str]:
    msgs = conv.get("messages")
    if not isinstance(msgs, list):
        return set()
    return {m["text"] for m in msgs if isinstance(m, dict) and isinstance(m.get("text"), str)}


def _check_conversations(rel: str, index: int, convs: list[Any], problems: list[Problem]) -> None:
    """Report conversations convomem-arena's ``parse_conversation`` cannot read: not an object,
    no ``messages`` list, or a message without string ``speaker`` and ``text``. One problem per
    conversation (its first bad message); it names indexes, never message text."""
    for ci, conv in enumerate(convs):
        reason = None
        if not isinstance(conv, dict):
            reason = f"conversation {ci} is not an object"
        elif not isinstance(conv.get("messages"), list):
            reason = f"conversation {ci}: messages missing or not a list"
        else:
            for mi, m in enumerate(conv["messages"]):
                if not isinstance(m, dict):
                    reason = f"conversation {ci}: message {mi} is not an object"
                else:
                    missing = [k for k in ("speaker", "text") if not isinstance(m.get(k), str)]
                    if missing:
                        reason = f"conversation {ci}: message {mi} has no {' or '.join(missing)}"
                if reason:
                    break
        if reason:
            problems.append(Problem(rel, index, reason))


def _speaker_mismatch(text: str, speaker: Any, convs: list[dict[str, Any]]) -> bool:
    """True if ``text`` is a message but no message with that text has ``speaker``."""
    if not isinstance(speaker, str):
        return False
    want = speaker.strip().lower()
    hits = [
        m.get("speaker")
        for c in convs
        if isinstance(c.get("messages"), list)
        for m in c["messages"]
        if isinstance(m, dict) and m.get("text") == text
    ]
    return bool(hits) and all(not isinstance(h, str) or h.strip().lower() != want for h in hits)


def _distinct_assignment(candidates: list[set[int]]) -> bool:
    """True if each evidence can be given its own conversation (bipartite matching)."""
    owner: dict[int, int] = {}

    def place(i: int, seen: set[int]) -> bool:
        for c in candidates[i]:
            if c in seen:
                continue
            seen.add(c)
            if c not in owner or place(owner[c], seen):
                owner[c] = i
                return True
        return False

    return all(place(i, set()) for i in range(len(candidates)))


def _in_order(texts: list[str], convs: list[dict[str, Any]]) -> bool:
    """Greedy: each evidence text in a later conversation than the previous one."""
    sets = [_message_texts(c) for c in convs]
    prev = -1
    for text in texts:
        nxt = next((i for i in range(prev + 1, len(sets)) if text in sets[i]), None)
        if nxt is None:
            return False
        prev = nxt
    return True


def _check_item(
    rel: str, index: int, raw: Any, category: str, count: int, problems: list[Problem]
) -> set[str]:
    """Check one item; return the ids of its conversations marked as evidence."""

    def bad(reason: str) -> None:
        problems.append(Problem(rel, index, reason))

    if not isinstance(raw, dict):
        bad("item is not an object")
        return set()
    for key in ("question", "answer"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            bad(f"{key} missing or empty")
    if "grading" in raw and raw["grading"] not in GRADINGS:
        bad('grading is not "rubric" or "exact"')
    convs = _conversations(raw)
    if not convs:
        bad("conversations missing or empty")
    if isinstance(raw.get("conversations"), list):
        _check_conversations(rel, index, raw["conversations"], problems)
    ev = raw.get("message_evidences")
    if not isinstance(ev, list):
        bad("message_evidences missing or not a list")
        ev = []
    elif len(ev) != count:
        bad(f"message_evidences has {len(ev)} entries, folder says {count}")
    marked = [c for c in convs if c.get("containsEvidence") is True]
    if len(ev) != len(marked):
        bad(
            f"message_evidences has {len(ev)} entries but {len(marked)} conversations "
            "are marked containsEvidence"
        )
    texts: list[str] = []
    found = True
    for e in ev:
        text = e.get("text") if isinstance(e, dict) else None
        if not isinstance(text, str) or not text:
            bad("message_evidences entry has no text")
            found = False
            continue
        texts.append(text)
        if not any(text in _message_texts(c) for c in convs):
            bad("evidence text is not a message of the item's conversations")
            found = False
        elif _speaker_mismatch(text, e.get("speaker"), convs):
            bad("evidence speaker differs from the conversation's")
    if found and texts:
        cands = [{i for i, c in enumerate(marked) if t in _message_texts(c)} for t in texts]
        if not _distinct_assignment(cands):
            bad("evidence does not come from distinct conversations")
        elif category == "changing_facts" and not _in_order(texts, marked):
            bad("changing evidence is not in conversation order")
    return {c["id"] for c in marked if isinstance(c.get("id"), str)}


def check_dataset(path: str | Path) -> list[Problem]:
    """Check the structure of the dataset directory ``path``; ``[]`` means it is valid."""
    root = Path(path)
    problems: list[Problem] = []
    base = root / EVIDENCE_ROOT
    if not base.is_dir():
        return [Problem(EVIDENCE_ROOT, None, "evidence directory not found")]
    used_by_file: dict[str, set[str]] = {}
    for cat_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        category = _FOLDER_TO_CATEGORY.get(cat_dir.name)
        rel_cat = f"{EVIDENCE_ROOT}/{cat_dir.name}"
        if category is None:
            problems.append(Problem(rel_cat, None, "unknown category folder"))
            continue
        for count_dir in sorted(p for p in cat_dir.iterdir() if p.is_dir()):
            m = _COUNT_DIR.fullmatch(count_dir.name)
            rel_dir = f"{rel_cat}/{count_dir.name}"
            if m is None:
                problems.append(Problem(rel_dir, None, "folder is not <N>_evidence"))
                continue
            if len(m.group(1)) > 1 and m.group(1).startswith("0"):
                problems.append(
                    Problem(rel_dir, None, "leading zero: convomem-arena reads only <N>_evidence")
                )
                continue
            count = int(m.group(1))
            allowed = CATEGORIES[category][1]
            if count not in allowed:
                problems.append(
                    Problem(
                        rel_dir,
                        None,
                        f"evidence count {count} not allowed (allowed: "
                        f"{', '.join(map(str, allowed))})",
                    )
                )
                continue
            for f in sorted(count_dir.glob("*.json")):
                rel = f"{rel_dir}/{f.name}"
                ids = used_by_file.setdefault(f.name, set())
                payload = _load(f, rel, problems)
                if payload is None:
                    continue
                items = payload.get("evidence_items") if isinstance(payload, dict) else None
                if not isinstance(items, list):
                    problems.append(Problem(rel, None, 'no "evidence_items" list'))
                    continue
                for i, raw in enumerate(items):
                    ids |= _check_item(rel, i, raw, category, count, problems)
    fill_base = root / FILLER_ROOT
    for name, used in sorted(used_by_file.items()):
        rel = f"{FILLER_ROOT}/{name}"
        if not (fill_base / name).is_file():
            problems.append(Problem(rel, None, "filler file missing for evidence file"))
            continue
        payload = _load(fill_base / name, rel, problems)
        if payload is None:
            continue
        try:
            filler = [(i, it["conversations"]) for i, it in enumerate(payload["evidence_items"])]
            if not all(isinstance(convs, list) for _, convs in filler):
                raise TypeError
        except (KeyError, TypeError):
            problems.append(Problem(rel, None, "not the filler layout"))
            continue
        for i, convs in filler:
            _check_conversations(rel, i, convs, problems)
        filler_ids = [c.get("id") for _, convs in filler for c in convs if isinstance(c, dict)]
        clash = {i for i in filler_ids if isinstance(i, str) and i in used}
        if clash:
            problems.append(
                Problem(rel, None, f"{len(clash)} evidence conversation(s) in the filler file")
            )
    return problems


def summarize(path: str | Path) -> dict[str, tuple[int, int]]:
    """Per category folder: (number of evidence files, number of items). Skips unreadable files."""
    out: dict[str, tuple[int, int]] = {}
    base = Path(path) / EVIDENCE_ROOT
    if not base.is_dir():
        return out
    for cat_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        if cat_dir.name not in _FOLDER_TO_CATEGORY:
            continue
        files = items = 0
        for f in sorted(cat_dir.glob("*_evidence/*.json")):
            files += 1
            try:
                items += len(json.loads(f.read_text(encoding="utf-8"))["evidence_items"])
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                pass
        out[cat_dir.name] = (files, items)
    return out
