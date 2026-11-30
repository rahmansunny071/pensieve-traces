"""Turn candidate facts into ConvoMem evidence items for the six categories.

Step 2 of 3 of the ConvoMem dataset builder (:func:`~pensieve_traces.builders.convomem.extract_candidates`
finds the facts; writing files is a later step). Output format and category names follow
https://huggingface.co/datasets/Salesforce/ConvoMem and convomem-arena's ``CATEGORIES``.

PRIVACY: this module does not redact. Evidence conversations, facts and questions are sent to the
endpoint behind ``client``. The caller must pass sessions that already went through
:func:`~pensieve_traces.prepare_for_output`. The ``sessions`` must be the same ones the candidates
were extracted from.

How an item is made (grouping by code, wording by the model):

* ``user_facts``, ``assistant_facts``, ``preferences``, ``implicit_connections``, ``abstention``:
  the model proposes groups of candidate numbers from their statements (``group_<category>.txt``);
  code checks each group's indices and its evidence count. The candidates are cut into chunks of
  ``group_chunk``, in input order, and a group never spans a chunk boundary.
* ``changing_facts``: code only. ``changing_value`` candidates with the same normalized
  ``subject``, sorted by the timestamp of their first message, neighbouring values that say the
  same thing merged (equal after normalizing, or the same numbers and one value's other words
  contained in the other's, so "Lisbon" and "moved to Lisbon last spring" are no change; a negation
  on one side only is a change), the latest 6 kept, at least 2 needed. A group with a missing
  timestamp is dropped. A subject with a single value first gets one model call
  (``link_changing.txt``, written for this repo) that may pick an earlier ``user_fact`` from another
  conversation holding the old value, since extraction sees one conversation at a time (#138). A
  message holding a value that a later one replaced never becomes evidence in another category:
  candidates drawn from it are dropped (``dropped_replaced_fact``).
* The model then writes the question and the answer (``items_<category>.txt``). It never writes
  evidence: the evidence messages are the candidates' verbatim messages. Preferences and implicit
  connections answers are rubrics; abstention answers are model-written.

Checks, each failure drops the item and bumps one :class:`Stats` counter: every evidence message
comes from a different conversation (``evidence_count == len(conversation_ids)``, as ConvoMem's
validator and convomem-arena require; checked before any wording call); evidence equals a full
message of its conversation; ``user_facts`` evidence is said by the user and ``assistant_facts``
evidence by the assistant (convomem-arena's ``wrong_evidence_speaker``; a candidate that also cites
messages by the other speaker, such as the user's question before a recommendation, keeps only the
expected speaker's messages as evidence); chronology of changing facts; the answer of a changing fact contains
its last value (numbers compared as numbers, so "$1,500" holds 1500); no question duplicates an earlier kept one; no other conversation gives the answer
away (convomem-arena's ``check_filler``, see ``_text.py``). With ``verify=True`` (the default)
two model checks follow:

* Stale check, for ``user_facts``, ``preferences`` and ``implicit_connections``: the statements of
  later conversations that share a content word with the item (at most 40, most shared first) go
  to the model with the evidence messages (``check_stale.txt``); ``STALE`` drops the item
  (``dropped_stale``). No related later statement, a missing timestamp or a failed or unreadable
  reply keep it.
* Answer check, for exact-graded items (``user_facts``, ``assistant_facts``, ``changing_facts``,
  ``abstention``): a model answers the question from the evidence conversations only
  (``verify_answer.txt``) and the category's judge prompt (copied from ConvoMem's
  ``AnsweringEvaluation.scala``) must say RIGHT, either alone or after a label such as "Answer:".
  Abstention passes when the model abstains.
* Rubric check, for rubric-graded items (``preferences``, ``implicit_connections``), only with
  ``verify_rubric=True`` (off by default: with a weak model it dropped more good items than bad
  ones, see issue #134; ``unverified_rubric`` counts the items kept without it). The model replies
  to the request as the assistant (``verify_respond.txt``) and a judge that also sees the evidence
  messages (``judge_rubric_evidence.txt``) says RIGHT, WRONG or UNSUPPORTED. Up to three tries,
  each with its own reply style: two WRONG drop the item, two RIGHT keep it, and UNSUPPORTED (the
  rubric asks for something the evidence does not support) drops it at once
  (``dropped_rubric_unsupported``, also counted in ``dropped_verification``).

The wording reply is ``[{"question", "answer"}]``, or a bare ``{"question", "answer"}`` object
(accepted in this step only).

Prompts are adapted from Salesforce ConvoMem (Apache-2.0), except ``verify_respond.txt``,
``judge_rubric_evidence.txt``, ``check_stale.txt`` and ``link_changing.txt``, which were written for
this repo (MIT); see
``prompts/`` and the repo ``NOTICE``.

Cache: with ``cache_dir`` every model call (groups, wording, answers, judges) is cached exactly as in
:func:`~pensieve_traces.builders.convomem.extract_candidates`: same directory rules, keyed on the
exact request messages and ``client.model``. Free-text replies are stored as a one-element list. A
rerun after a crash makes no repeated call.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from importlib import resources
from typing import Any

from pensieve_traces.builders.convomem._common import (
    cache_path,
    cache_read,
    cache_write,
    open_cache_dir,
    parse_object_reply,
    parse_reply,
    strip_think,
)
from pensieve_traces.builders.convomem._text import (
    content_words,
    is_number,
    norm,
    numbers,
    specifics,
    words,
)
from pensieve_traces.builders.convomem.extract import PROMPT_DELIMITER, Candidate
from pensieve_traces.builders.llm import ChatClient, ModelClientError
from pensieve_traces.model import Session
from pensieve_traces.writers.convomem import sessions_to_conversations_with_ids

__all__ = [
    "CATEGORIES",
    "GRADINGS",
    "ITEM_PROMPT_FILES",
    "EvidenceItem",
    "EvidenceMessage",
    "Stats",
    "build_items",
    "default_grading",
    "item_prompt_hashes",
]

log = logging.getLogger(__name__)

# category -> (dataset folder, allowed evidence counts); same as convomem-arena data.py CATEGORIES.
CATEGORIES: dict[str, tuple[str, tuple[int, ...]]] = {
    "user_facts": ("user_evidence", (1, 2, 3, 4, 5, 6)),
    "assistant_facts": ("assistant_facts_evidence", (1, 2, 3, 4, 5, 6)),
    "changing_facts": ("changing_evidence", (2, 3, 4, 5, 6)),
    "abstention": ("abstention_evidence", (1, 2, 3)),
    "preferences": ("preference_evidence", (1, 2)),
    "implicit_connections": ("implicit_connection_evidence", (1, 2, 3)),
}
# Candidate kinds each grouped category draws from (changing_facts is built by code).
_POOLS: dict[str, tuple[str, ...]] = {
    "user_facts": ("user_fact",),
    "assistant_facts": ("assistant_fact",),
    "preferences": ("preference",),
    "implicit_connections": ("user_fact", "preference"),
    "abstention": ("user_fact", "assistant_fact", "preference"),
}
_FACT_CATEGORIES = ("user_facts", "assistant_facts", "changing_facts")
# convomem-arena's EXPECTED_SPEAKER: who must have said the evidence of these categories.
_EXPECTED_SPEAKER = {"user_facts": "User", "assistant_facts": "Assistant"}
_RUBRIC_CATEGORIES = ("preferences", "implicit_connections")
GRADINGS = ("rubric", "exact")  # how an item is graded: against a rubric, or against a gold answer


def default_grading(category: str) -> str:
    """The grading a category has unless an item says otherwise."""
    if category not in CATEGORIES:
        raise ValueError(f"unknown category: {category!r}")
    return "rubric" if category in _RUBRIC_CATEGORIES else "exact"


FILLER_THRESHOLD = 0.8
ITEM_PROMPT_FILES = (
    *(f"group_{c}.txt" for c in _POOLS),
    *(f"items_{c}.txt" for c in CATEGORIES),
    "verify_answer.txt",
    "verify_respond.txt",
    "link_changing.txt",
    "judge_default.txt",
    "judge_rubric_evidence.txt",
    "check_stale.txt",
    "judge_user_facts_single.txt",
    "judge_user_facts_multi.txt",
    "judge_abstention.txt",
)
_PROMPTS = resources.files("pensieve_traces.builders.convomem") / "prompts"
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
# A verdict at the start of the reply, optionally after a label such as "Answer:" or "**Verdict**:".
_LABEL = r"\W*(?:(?:final\s+)?(?:answer|verdict|judg(?:e)?ment|result|response|evaluation|grade)\W*:\W*)?"
_VERDICT = re.compile(_LABEL + r"(RIGHT|WRONG)\b", re.IGNORECASE)
_RUBRIC_VERDICT = re.compile(_LABEL + r"(RIGHT|WRONG|UNSUPPORTED)\b", re.IGNORECASE)
_STALE_VERDICT = re.compile(_LABEL + r"(STALE|CURRENT)\b", re.IGNORECASE)
# The opt-in rubric check: up to this many tries, each with its own reply style; two failed tries
# drop the item, two passed ones keep it.
_RUBRIC_STYLES = (
    "",
    " Keep the reply short and concrete.",
    " Make the reply fit everything the conversations say about the person.",
)
# The stale check runs for these categories (assistant_facts record what was said, changing_facts
# are about change, abstention has its own filler check).
_STALE_CATEGORIES = ("user_facts", "preferences", "implicit_connections")
_STALE_MAX_STATEMENTS = 40
_MAX_CHANGING = 6


@dataclass(frozen=True)
class EvidenceMessage:
    """One evidence message: the full, verbatim message of a conversation."""

    conversation_id: str
    message_id: str
    speaker: str
    text: str


@dataclass
class EvidenceItem:
    category: str
    evidence_count: int  # number of evidence messages, the ``<N>_evidence`` folder
    question: str
    answer: str
    evidence: list[EvidenceMessage]
    conversation_ids: list[str]  # the evidence conversations, in evidence order
    # "rubric" (the answer is a rubric) or "exact" (a gold answer); "" = the category's default.
    # ``build_items`` always uses the default; another value is set by constructing the item.
    grading: str = ""

    def __post_init__(self) -> None:
        if not self.grading:
            self.grading = default_grading(self.category)
        elif self.grading not in GRADINGS:
            raise ValueError(f"grading must be one of {GRADINGS}, got {self.grading!r}")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Stats:
    model_calls: int = 0
    cache_hits: int = 0
    failed_calls: int = 0  # model calls that raised ModelClientError
    groups_proposed: int = 0
    dropped_bad_json: int = 0  # a JSON reply that could not be parsed
    dropped_bad_group: int = 0  # bad indices, wrong size, or evidence count out of range
    dropped_missing_fields: int = 0  # wording reply without a usable question and answer
    dropped_shared_conversation: int = 0  # two evidence messages in one conversation
    dropped_evidence_not_verbatim: int = 0
    dropped_wrong_speaker: int = (
        0  # user_facts said by the assistant, or assistant_facts by the user
    )
    dropped_chronology: int = 0
    dropped_replaced_fact: int = 0  # a candidate whose message holds a value later replaced
    linked_earlier_values: int = 0  # user facts found to hold an earlier value of a subject (#138)
    dropped_bad_link: int = 0  # link replies with a bad index, no value or the same value
    dropped_answer_mismatch: int = 0
    dropped_duplicate_question: int = 0
    dropped_answer_in_filler: int = 0
    dropped_topic_in_filler: int = 0
    dropped_stale: int = 0  # a later conversation makes the evidence out of date (verify)
    dropped_verification: int = 0
    dropped_rubric_unsupported: int = 0  # part of dropped_verification: the rubric judge said
    # UNSUPPORTED (verify_rubric)
    unverified_rubric: int = 0  # kept rubric items that the opt-in rubric check did not run on
    dropped_verification_by_category: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(CATEGORIES, 0)
    )
    items: int = 0
    items_by_category: dict[str, int] = field(default_factory=lambda: dict.fromkeys(CATEGORIES, 0))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _load(name: str) -> str:
    text = (_PROMPTS / name).read_text(encoding="utf-8")
    _, sep, body = text.partition(PROMPT_DELIMITER + "\n")
    if not sep:
        raise ValueError(f"prompt {name} has no {PROMPT_DELIMITER} line")
    return body


def item_prompt_hashes() -> dict[str, str]:
    """SHA-256 of each prompt file added by this step, keyed by file name (like ``prompt_hashes``)."""
    return {n: hashlib.sha256((_PROMPTS / n).read_bytes()).hexdigest() for n in ITEM_PROMPT_FILES}


def _fill(template: str, **values: str) -> str:
    """Single-pass ``{name}`` substitution, so a value that contains ``{other}`` stays as text."""
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


class _Run:
    def __init__(
        self,
        client: ChatClient,
        sessions: list[Session],
        cache_dir: str | os.PathLike[str] | None,
        stats: Stats,
    ) -> None:
        self.client = client
        self.stats = stats
        self.cache = open_cache_dir(cache_dir)
        conversations, id_map = sessions_to_conversations_with_ids(sessions)
        self.order = [c["id"] for c in conversations]
        self.messages: dict[str, list[dict[str, str]]] = {
            c["id"]: c["messages"] for c in conversations
        }
        self.position = {
            cid: {mid: i for i, mid in reversed(list(enumerate(ids)))}
            for cid, ids in id_map.items()
        }
        self._filler: list[tuple[str, set[str], set[str]]] | None = None

    def ask(
        self, prompt: str, *, json_reply: bool, parse: Callable[[str], list[Any]] = parse_reply
    ) -> list[Any] | None:
        """One cached model call; ``None`` after a failed call or an unparseable JSON reply.

        ``parse`` turns a JSON reply into a list (default: the shared tolerant ``parse_reply``)."""
        request = [{"role": "user", "content": prompt}]
        path = cache_path(self.cache, request, self.client.model) if self.cache else None
        reply = cache_read(path) if path else None
        if reply is not None:
            self.stats.cache_hits += 1
            return reply
        self.stats.model_calls += 1
        try:
            raw = self.client.chat(request)
        except ModelClientError:
            self.stats.failed_calls += 1
            return None
        if json_reply:
            try:
                reply = parse(raw)
            except (ValueError, TypeError):
                self.stats.dropped_bad_json += 1
                return None
        else:
            reply = [strip_think(raw)]
        if path:
            cache_write(path, reply)
        return reply

    def verbatim(self, ev: EvidenceMessage) -> bool:
        i = self.position.get(ev.conversation_id, {}).get(ev.message_id)
        if i is None:
            return False
        m = self.messages[ev.conversation_id][i]
        return m["text"] == ev.text and m["speaker"] == ev.speaker

    def filler(self, evidence_ids: set[str]) -> list[tuple[str, set[str], set[str]]]:
        if self._filler is None:
            self._filler = [
                (cid, set(words(m["text"])), numbers(m["text"]))
                for cid in self.order
                for m in self.messages[cid]
            ]
        return [f for f in self._filler if f[0] not in evidence_ids]


def _evidence_of(group: list[Candidate], speaker: str | None = None) -> list[EvidenceMessage]:
    """The group's messages, each once. With ``speaker``, a candidate that cites a message by that
    speaker keeps only those: the extractor often cites the user's question with the assistant's
    recommendation, and ConvoMem evidence is the assistant's message alone (#138). A candidate with
    no message by ``speaker`` keeps all of them, so the speaker check still drops it."""
    seen: set[tuple[str, str]] = set()
    out: list[EvidenceMessage] = []
    for c in group:
        rows = list(zip(c.message_ids, c.speakers, c.texts, strict=False))
        if speaker and any(s == speaker for _, s, _ in rows):
            rows = [r for r in rows if r[1] == speaker]
        for mid, speaker_, text in rows:
            if (c.conversation_id, mid) not in seen:
                seen.add((c.conversation_id, mid))
                out.append(EvidenceMessage(c.conversation_id, mid, speaker_, text))
    return out


def _facts_text(group: list[Candidate]) -> str:
    blocks = []
    for n, c in enumerate(group, 1):
        lines = [f"Fact {n}: {c.statement}"]
        lines += [
            f"  Evidence message ({s}): {t}" for s, t in zip(c.speakers, c.texts, strict=False)
        ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _model_groups(
    run: _Run, category: str, pool: list[Candidate], chunk: int
) -> list[list[Candidate]]:
    max_size = CATEGORIES[category][1][-1]
    template = _load(f"group_{category}.txt")
    out: list[list[Candidate]] = []
    for start in range(0, len(pool), chunk):
        part = pool[start : start + chunk]
        statements = "\n".join(
            f"[{i}] ({c.speakers[0] if c.speakers else '?'}) {c.statement}"
            for i, c in enumerate(part)
        )
        reply = run.ask(
            _fill(template, max_size=str(max_size), statements=statements), json_reply=True
        )
        for entry in reply or []:
            run.stats.groups_proposed += 1
            idx = entry.get("indices") if isinstance(entry, dict) else None
            if (
                not isinstance(idx, list)
                or not idx
                or not all(
                    isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(part)
                    for i in idx
                )
                or len(set(idx)) > max_size
            ):
                run.stats.dropped_bad_group += 1
                continue
            out.append([part[i] for i in sorted(set(idx))])
    return out


# Words that reverse or end a value ("no car", "doesn't own a car", "sold the car"); apostrophes are
# removed first, so "isn't" is "isnt".
_NEGATIONS = {
    *("no", "not", "never", "none", "without", "longer", "cannot", "cant", "wont"),
    *("dont", "doesnt", "didnt", "isnt", "arent", "wasnt", "werent", "hasnt", "havent", "hadnt"),
    *("sold", "quit", "stopped", "left", "ended", "cancelled", "canceled", "gave"),
}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _other_words(value: str) -> set[str]:
    """The words of ``value`` that are not numbers, apostrophes dropped ("isn't" -> "isnt")."""
    return set(words(_NUMBER.sub(" ", value.replace("'", "").replace("\u2019", ""))))


def _same_value(x: str, y: str) -> bool:
    """Is ``y`` the same value as ``x``, worded differently? Equal after normalizing, or the same
    numbers and one's other words contained in the other's ("Lisbon" and "moved to Lisbon last
    spring"). A negation word on one side only ("no car" and "car") is a change."""
    if norm(x) == norm(y):
        return True
    if numbers(x) != numbers(y):
        return False
    wx, wy = _other_words(x), _other_words(y)
    if (wx & _NEGATIONS) != (wy & _NEGATIONS):
        return False
    return wx <= wy or wy <= wx


def _changing_runs(run: _Run, candidates: list[Candidate]) -> list[list[list[Candidate]]]:
    """Per subject whose value changed at least once, its values in time order as *runs*: each run
    is the consecutive candidates that say the same thing (a value stated again before it changed),
    so the groups have at least two runs. A group with a missing timestamp is dropped."""
    by_subject: dict[str, list[Candidate]] = {}
    for c in candidates:
        key = norm(c.subject or "")
        if c.kind == "changing_value" and key and norm(c.value or ""):
            by_subject.setdefault(key, []).append(c)
    out: list[list[list[Candidate]]] = []
    for group in by_subject.values():
        stamps = [c.timestamps[0] if c.timestamps else None for c in group]
        try:
            if any(t is None for t in stamps):
                raise TypeError("missing timestamp")
            ordered = [c for _, c in sorted(zip(stamps, group, strict=True), key=lambda p: p[0])]  # type: ignore[arg-type,return-value]
        except TypeError:
            run.stats.dropped_chronology += 1
            continue
        runs: list[list[Candidate]] = []
        for c in ordered:
            if runs and _same_value(runs[-1][-1].value or "", c.value or ""):
                runs[-1].append(c)  # same value again is no change
            else:
                runs.append([c])
        if len(runs) >= 2:
            out.append(runs)
    return out


def _parse_links(raw: str) -> list[Any]:
    """The link reply: ``[{"index", "value"}]``, or a bare ``{"index", "value"}`` object."""
    try:
        return parse_reply(raw)
    except (ValueError, TypeError) as exc:
        found = parse_object_reply(raw, {"index", "value"})
        if found is None:
            raise exc from None
        return [found]


def _first_time(c: Candidate) -> Any:
    return c.timestamps[0] if c.timestamps else None


def _link_earlier_values(run: _Run, candidates: list[Candidate], chunk: int) -> list[Candidate]:
    """Earlier values for subjects that have only one ``changing_value`` (#138).

    The extractor sees one conversation at a time, so a value stated before it changed ("bulk
    orders ship with FedEx") is usually tagged ``user_fact``, and only the later message ("now UPS,
    replacing FedEx") is a ``changing_value``. For each subject with a single value, one model call
    (``link_changing.txt``) is shown up to ``chunk`` user facts from other conversations that come
    before it, each with its message text and picks the one that states an earlier, different value of that subject. Code
    checks the index, the timestamp order and that the value differs; the picked fact is returned as
    a new ``changing_value`` candidate with the same messages, and the original then counts as
    replaced, so it is never evidence in another category."""
    by_subject: dict[str, list[Candidate]] = {}
    for c in candidates:
        key = norm(c.subject or "")
        if c.kind == "changing_value" and key and norm(c.value or ""):
            by_subject.setdefault(key, []).append(c)
    template = _load("link_changing.txt")
    added: list[Candidate] = []
    for group in by_subject.values():
        if len(group) != 1 or _first_time(group[0]) is None:
            continue
        latest = group[0]
        earlier = sorted(
            (
                c
                for c in candidates
                if c.kind == "user_fact"
                and c.conversation_id != latest.conversation_id
                and _first_time(c) is not None
                and _first_time(c) < _first_time(latest)
            ),
            key=_first_time,
        )[-chunk:]
        if not earlier:
            continue
        # The message text too: extraction merges facts drawn from the same message and keeps only
        # the first statement, so the statement alone can hide the old value.
        facts = "\n".join(
            f"[{i}] {c.statement}\n    Message: " + " / ".join(c.texts)
            for i, c in enumerate(earlier)
        )
        prompt = _fill(
            template,
            subject=latest.subject or "",
            value=latest.value or "",
            statement=latest.statement,
            facts=facts,
        )
        reply = run.ask(prompt, json_reply=True, parse=_parse_links)
        entry = reply[0] if reply else None
        if not isinstance(entry, dict):
            continue
        i, value = entry.get("index"), entry.get("value")
        if (
            not isinstance(i, int)
            or isinstance(i, bool)
            or not 0 <= i < len(earlier)
            or not isinstance(value, str)
            or not value.strip()
            or _same_value(value, latest.value or "")
        ):
            run.stats.dropped_bad_link += 1
            continue
        found = earlier[i]
        added.append(
            replace(found, kind="changing_value", subject=latest.subject, value=value.strip())
        )
        run.stats.linked_earlier_values += 1
    return added


def _replaced_messages(groups: list[list[list[Candidate]]]) -> set[tuple[str, str]]:
    """(conversation id, message id) of every message that holds a value a later one replaced:
    every candidate of every run but the last, including a value that was stated again."""
    return {
        (c.conversation_id, mid)
        for runs in groups
        for r in runs[:-1]
        for c in r
        for mid in c.message_ids
    }


def _has_value(answer: str, value: str) -> bool:
    """Does ``answer`` contain ``value``? Numbers compare as numbers ("$1,500" holds 1500); the
    rest of the value, and values without numbers, compare as normalized word sequences."""
    nums = numbers(value)
    if not nums:
        return f" {norm(value)} " in f" {norm(answer)} "
    rest = words(_NUMBER.sub(" ", value))
    return nums <= numbers(answer) and set(rest) <= set(words(answer))


def _parse_wording(raw: str) -> list[Any]:
    """The wording reply: ``[{"question", "answer"}]`` as usual, or a bare ``{"question", "answer"}``
    object (alone or in prose), which only this step accepts."""
    try:
        return parse_reply(raw)
    except (ValueError, TypeError) as exc:
        found = parse_object_reply(raw, {"question", "answer"})
        if found is None:
            raise exc from None
        return [found]


def _wording(run: _Run, category: str, group: list[Candidate]) -> tuple[str, str] | None:
    prompt = _fill(_load(f"items_{category}.txt"), facts=_facts_text(group))
    reply = run.ask(prompt, json_reply=True, parse=_parse_wording)
    if reply is None:
        return None
    entry = reply[0] if reply else None
    q = entry.get("question") if isinstance(entry, dict) else None
    a = entry.get("answer") if isinstance(entry, dict) else None
    if not (isinstance(q, str) and q.strip() and isinstance(a, str) and a.strip()):
        run.stats.dropped_missing_fields += 1
        return None
    return q.strip(), a.strip()


def _in_filler(run: _Run, item: EvidenceItem) -> str | None:
    """convomem-arena ``check_filler``: the counter name to bump, or ``None`` if the item passes."""
    if item.category in _FACT_CATEGORIES:
        terms, minimum, counter = (
            specifics(item.answer, item.question),
            2,
            "dropped_answer_in_filler",
        )
    elif item.category == "abstention":
        terms, minimum, counter = content_words(item.question), 3, "dropped_topic_in_filler"
    else:
        return None
    if len(terms) < minimum:
        return None
    for _, ws, ns in run.filler(set(item.conversation_ids)):
        hits = [t for t in terms if (t in ns if is_number(t) else t in ws)]
        if counter == "dropped_answer_in_filler" and all(is_number(h) for h in hits):
            continue  # numbers alone recur by coincidence
        if len(hits) / len(terms) >= FILLER_THRESHOLD:
            return counter
    return None


def _judge_file(item: EvidenceItem) -> str:
    """The judge prompt: the evidence-aware rubric judge for a rubric-graded item, whatever its
    category (the order convomem-arena reads ``grading`` in), else the category's own judge."""
    if item.grading == "rubric":
        return "judge_rubric_evidence.txt"
    if item.category == "user_facts":
        return (
            "judge_user_facts_single.txt"
            if item.evidence_count == 1
            else "judge_user_facts_multi.txt"
        )
    if item.category == "abstention":
        return "judge_abstention.txt"
    return "judge_default.txt"


def _verify_file(item: EvidenceItem) -> str:
    """Rubric-graded items are requests to the assistant, so the model replies to them; every other
    item answers a question about the person."""
    return "verify_respond.txt" if item.grading == "rubric" else "verify_answer.txt"


def _conversation_blocks(run: _Run, item: EvidenceItem) -> str:
    wanted = set(item.conversation_ids)
    blocks = []
    for n, cid in enumerate((c for c in run.order if c in wanted), 1):
        lines = "\n".join(f"{m['speaker']}: {m['text']}" for m in run.messages[cid])
        blocks.append(f"Conversation {n}:\n{lines}")
    return "\n\n".join(blocks)


def _first_text(reply: list[Any] | None) -> str | None:
    return reply[0] if reply and isinstance(reply[0], str) else None


def _verified(run: _Run, item: EvidenceItem) -> bool:
    """The answer check of an exact-graded item: one answer from the evidence conversations, one
    judge call that must say RIGHT."""
    answered = _first_text(
        run.ask(
            _fill(
                _load(_verify_file(item)),
                conversations=_conversation_blocks(run, item),
                question=item.question,
            ),
            json_reply=False,
        )
    )
    if answered is None:
        return False
    if item.evidence_count == 1:
        evidence = item.evidence[0].text
    else:
        evidence = "\n".join(
            f"Evidence Message {i}: {e.text}" for i, e in enumerate(item.evidence, 1)
        )
    verdict = _first_text(
        run.ask(
            _fill(
                _load(_judge_file(item)),
                question=item.question,
                answer=item.answer,
                response=answered,
                evidence=evidence,
            ),
            json_reply=False,
        )
    )
    match = _VERDICT.match(verdict) if verdict else None
    return bool(match and match.group(1).upper() == "RIGHT")


def _rubric_try(run: _Run, item: EvidenceItem, conversations: str, style: str) -> str:
    """One try of the rubric check: ``RIGHT``, ``WRONG`` or ``UNSUPPORTED`` (a failed call or an
    unreadable verdict is ``WRONG``)."""
    reply = _first_text(
        run.ask(
            _fill(
                _load("verify_respond.txt"),
                conversations=conversations,
                question=item.question,
                style=style,
            ),
            json_reply=False,
        )
    )
    if reply is None:
        return "WRONG"
    evidence = "\n".join(f"{e.speaker}: {e.text}" for e in item.evidence)
    verdict = _first_text(
        run.ask(
            _fill(
                _load("judge_rubric_evidence.txt"),
                question=item.question,
                evidence=evidence,
                answer=item.answer,
                response=reply,
            ),
            json_reply=False,
        )
    )
    match = _RUBRIC_VERDICT.match(verdict) if verdict else None
    return match.group(1).upper() if match else "WRONG"


def _verified_rubric(run: _Run, item: EvidenceItem) -> bool:
    """The opt-in rubric check: tries in turn, each with its own reply style, until two pass (keep)
    or two fail (drop); an ``UNSUPPORTED`` verdict drops the item at once."""
    conversations = _conversation_blocks(run, item)
    passed = failed = 0
    for style in _RUBRIC_STYLES:
        verdict = _rubric_try(run, item, conversations, style)
        if verdict == "UNSUPPORTED":
            run.stats.dropped_rubric_unsupported += 1
            return False
        if verdict == "RIGHT":
            passed += 1
        else:
            failed += 1
        if passed == 2:
            return True
        if failed == 2:
            return False
    return passed > failed


def _latest(group: list[Candidate]) -> datetime | None:
    stamps = [t for c in group for t in c.timestamps]
    if not stamps or any(t is None for t in stamps):
        return None
    return max(t for t in stamps if t is not None)


def _stale(run: _Run, item: EvidenceItem, group: list[Candidate], pool: list[Candidate]) -> bool:
    """The stale check: one model call with the item's evidence and the related statements of
    later conversations (sharing a content word with the evidence or the item, most shared first,
    at most ``_STALE_MAX_STATEMENTS``). ``True`` only when the model says STALE; no later related
    statement, a missing timestamp, a failed call or an unreadable reply keep the item."""
    latest = _latest(group)
    if latest is None:
        return False
    own = set(item.conversation_ids)
    terms = set(
        content_words(" ".join([item.question, item.answer, *(e.text for e in item.evidence)]))
    )
    scored = []
    seen: set[str] = set()
    for n, c in enumerate(pool):
        if c.conversation_id in own or not c.timestamps or any(t is None for t in c.timestamps):
            continue
        if min(t for t in c.timestamps if t is not None) <= latest or c.statement in seen:
            continue
        shared = len(terms & set(content_words(c.statement)))
        if shared:
            seen.add(c.statement)
            scored.append((-shared, n, c.statement))
    if not scored:
        return False
    later = "\n".join(f"- {s}" for _, _, s in sorted(scored)[:_STALE_MAX_STATEMENTS])
    evidence = "\n".join(f"{e.speaker}: {e.text}" for e in item.evidence)
    verdict = _first_text(
        run.ask(_fill(_load("check_stale.txt"), evidence=evidence, later=later), json_reply=False)
    )
    match = _STALE_VERDICT.match(verdict) if verdict else None
    return bool(match and match.group(1).upper() == "STALE")


def build_items(
    candidates: list[Candidate],
    sessions: list[Session],
    client: ChatClient,
    *,
    verify: bool = True,
    verify_rubric: bool = False,
    cache_dir: str | os.PathLike[str] | None = None,
    group_chunk: int = 50,
    categories: Iterable[str] | None = None,
    stats: Stats | None = None,
) -> tuple[list[EvidenceItem], Stats]:
    """Build evidence items for all six categories (or only ``categories``) from ``candidates``.

    ``categories`` is any subset of :data:`CATEGORIES`' names; an unknown name raises
    ``ValueError`` before any model call. Skipped categories cost no model call and keep a zero in
    ``Stats.items_by_category``. A question is only deduplicated against the chosen categories, so
    a subset can keep a question that the full build drops as a duplicate of a skipped category's.
    The earlier-value link step runs only when ``changing_facts`` is chosen, so without it a user
    fact that a later conversation replaced can still be ``user_facts`` evidence.

    ``sessions`` must be the redacted sessions the candidates came from (see the module
    docstring). Returns the items, in category order, and the :class:`Stats` (pass ``stats`` to
    reuse one). ``group_chunk >= 1`` is the number of candidates per grouping call. ``verify``
    runs the stale check and the answer check; ``verify_rubric`` (needs ``verify``) adds the
    rubric check for rubric-graded items (see the module docstring). A failed model
    call or unusable reply only loses that group or item and is counted, never raised.
    """
    if group_chunk < 1:
        raise ValueError("group_chunk must be >= 1")
    wanted = set(CATEGORIES if categories is None else categories)
    if wanted - set(CATEGORIES):
        raise ValueError(f"unknown categories: {sorted(wanted - set(CATEGORIES))}")
    stats = stats if stats is not None else Stats()
    run = _Run(client, sessions, cache_dir, stats)
    items: list[EvidenceItem] = []
    seen_questions: set[str] = set()
    if "changing_facts" in wanted:
        candidates = candidates + _link_earlier_values(run, candidates, group_chunk)
    runs_by_subject = _changing_runs(run, candidates)
    merged = [[r[-1] for r in runs] for runs in runs_by_subject]  # a repeated value: the later one
    replaced = _replaced_messages(runs_by_subject)
    # A fact a later conversation replaced is not current: it is never evidence outside changing_facts.
    stale = {
        id(c)
        for c in candidates
        if c.kind != "changing_value"
        and any((c.conversation_id, m) in replaced for m in c.message_ids)
    }
    stats.dropped_replaced_fact += len(stale)
    for category, (_, counts) in CATEGORIES.items():
        if category not in wanted:
            continue
        if category == "changing_facts":
            groups = [g[-_MAX_CHANGING:] for g in merged]
        else:
            pool = [c for c in candidates if c.kind in _POOLS[category]]
            pool = [c for c in pool if id(c) not in stale]
            groups = _model_groups(run, category, pool, group_chunk) if pool else []
        for group in groups:
            evidence = _evidence_of(group, _EXPECTED_SPEAKER.get(category))
            if len(evidence) not in counts:
                stats.dropped_bad_group += 1
                continue
            if len({e.conversation_id for e in evidence}) != len(evidence):
                stats.dropped_shared_conversation += 1  # ConvoMem: one conversation per evidence
                continue
            if not all(run.verbatim(e) for e in evidence):
                stats.dropped_evidence_not_verbatim += 1
                continue
            expected = _EXPECTED_SPEAKER.get(category)
            if expected and any(e.speaker != expected for e in evidence):
                stats.dropped_wrong_speaker += 1  # convomem-arena's wrong_evidence_speaker
                continue
            worded = _wording(run, category, group)
            if worded is None:
                continue
            question, answer = worded
            if category == "changing_facts" and not _has_value(answer, group[-1].value or ""):
                stats.dropped_answer_mismatch += 1
                continue
            key = norm(question)
            if key in seen_questions:
                stats.dropped_duplicate_question += 1
                continue
            cids = list(dict.fromkeys(e.conversation_id for e in evidence))
            item = EvidenceItem(category, len(evidence), question, answer, evidence, cids)
            counter = _in_filler(run, item)
            if counter:
                setattr(stats, counter, getattr(stats, counter) + 1)
                continue
            if verify and category in _STALE_CATEGORIES and _stale(run, item, group, candidates):
                stats.dropped_stale += 1
                continue
            if verify and item.grading == "rubric" and not verify_rubric:
                stats.unverified_rubric += 1
            elif verify and not (
                _verified_rubric(run, item) if item.grading == "rubric" else _verified(run, item)
            ):
                stats.dropped_verification += 1
                stats.dropped_verification_by_category[category] += 1
                continue
            seen_questions.add(key)
            items.append(item)
            stats.items += 1
            stats.items_by_category[category] += 1
    log.info("build_items: %s", json.dumps(stats.to_dict()))
    return items, stats
