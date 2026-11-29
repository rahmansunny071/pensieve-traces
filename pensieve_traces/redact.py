"""Redaction pass for canonical sessions, built on teich's ``TraceAnonymizer``.

``teich`` is an optional dependency (the ``redact`` extra, installed from GitHub, not PyPI) and is
imported lazily. Every writer must obtain its session through :func:`prepare_for_output`, which redacts
by default, warns when redaction is disabled and never falls back to unredacted output when
redaction cannot run.

teich 0.3.8 leaves an email address unredacted when a period follows it directly (``mail a@b.invalid.``);
:class:`_EmailPeriodGuard` closes that gap before teich runs, with the same placeholder as the bare
address. The same guard redacts an address next to a literal backslash escape (``\\n``, ``\\r``, ``\\t``),
which teich skips. :class:`_ChatPiiGuard` then replaces payment card numbers (Luhn check), IBANs (mod 97)
and an undashed SSN-style number after "SSN" in teich's output (``redacted_card_N``,
``redacted_iban_N``, ``redacted_ssn_N``). Redaction is best-effort pattern matching: review anything before you publish it. It was tuned
on coding sessions and misses much chat personal data (see the docs page "Redaction and privacy", docs/concepts/redaction.md).
"""

from __future__ import annotations

import copy
import json
import re
import warnings
import weakref
from collections.abc import Iterable, Iterator
from pathlib import PurePosixPath
from typing import Any, Protocol

from pensieve_traces._version import install_command
from pensieve_traces.model import Session

__all__ = ["Anonymizer", "RedactionUnavailableError", "prepare_for_output", "redact_session"]

_DISABLED_WARNING = "Redaction disabled: output may contain secrets, emails and local paths."


class RedactionUnavailableError(ImportError):
    """Raised when redaction is requested but teich is not importable."""


class Anonymizer(Protocol):
    """The subset of teich's ``TraceAnonymizer`` used here."""

    def anonymize_text(self, text: str) -> str: ...

    def anonymize_value(self, value: Any) -> Any: ...


def _default_anonymizer() -> Anonymizer:
    try:
        from teich.anonymize import TraceAnonymizer
    except ImportError as exc:
        raise RedactionUnavailableError(
            f"Redaction needs the optional dependency: {install_command('redact')}"
        ) from exc
    return TraceAnonymizer()


# teich's email local part and its lookbehind, then a domain, then the period(s) teich fails on. The
# lookahead is teich's own boundary without the dot, so ``a@b.invalid.com`` (teich reads ``.com`` as
# part of the domain) is left to teich while ``a@b.invalid.`` and ``a@b.invalid.\u201d`` are caught.
_EMAIL_DOT = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]*"
    r"@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*)(\.+)(?![.A-Za-z0-9_%+-])"
)
# An address next to a literal backslash escape (``\n``, ``\r`` or ``\t``, two characters), before or
# after it. teich skips a match whose neighbouring character is a backslash or whose whitespace-
# delimited segment contains one (``_looks_like_non_email_reference``), and the escape's letter is
# itself a valid local-part character, so ``\njdoe@x.invalid`` and ``jdoe@x.invalid\n`` both survive.
# The address alone is handed to teich. The lookahead is teich's boundary, so ``.com`` stays part of
# the domain; a period after the address is the job of ``_EMAIL_DOT``.
_ADDR = r"[A-Za-z0-9][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
_EMAIL_ESCAPE = re.compile(
    rf"((?:\\[nrt])+)({_ADDR})(?![A-Za-z0-9_%+-])"  # after an escape
    rf"|(?<![A-Za-z0-9._%+-])({_ADDR})(?=\\[nrt])"  # before an escape
)
# teich's own email pattern (without its lookbehind/lookahead), to check a candidate is exactly one.
_TEICH_EMAIL = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]*@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
)


class _EmailPeriodGuard:
    r"""Wraps an anonymizer so an email directly followed by ``.``, or next to a literal
    ``\n``, ``\r`` or ``\t`` escape (two characters), is redacted too.

    Each such address is handed to the wrapped anonymizer on its own (exactly what teich matches
    without the period), so it gets the same placeholder as the bare address anywhere in the
    session, and across sessions that share the wrapped anonymizer. The dots and escapes are kept.
    """

    def __init__(self, inner: Anonymizer) -> None:
        self._inner = inner

    def _pre(self, text: str) -> str:
        if "@" not in text:
            return text
        if "\\" in text:
            text = _EMAIL_ESCAPE.sub(self._replace_escape, text)
        return _EMAIL_DOT.sub(self._replace, text)

    def _replace_escape(self, m: re.Match[str]) -> str:
        after, addr = (m[1] or "", m[2] or m[3])
        # Same rule as _replace: leave KEY=value assignments and anything teich would not read as
        # exactly one address to teich's own rules, unchanged.
        # A following "=" (``addr.password=secret``: the key reads as part of the domain) is left to
        # teich as well, so its assignment rules still see the key name.
        if (
            "=" in addr
            or not _TEICH_EMAIL.fullmatch(addr)
            or m.string[m.end() : m.end() + 1] == "="
        ):
            return m[0]
        return after + self._inner.anonymize_text(addr)

    def _replace(self, m: re.Match[str]) -> str:
        addr = m[1]
        # teich's local part also matches ``KEY=value`` assignments; hand those (and anything
        # teich would not read as exactly one address) to teich's own rules unchanged, or only a
        # piece of a secret like ``password=P@ssw0rd.!x`` would be redacted.
        if "=" in addr or not _TEICH_EMAIL.fullmatch(addr):
            return m[0]
        return self._inner.anonymize_text(addr) + m[2]

    def _walk(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._pre(value)
        if isinstance(value, list):
            return [self._walk(v) for v in value]
        if isinstance(value, dict):
            # Rebuilt, not mutated; keys change only when they hold such an email, so the
            # key-aware rules inside teich still see the original key names.
            return {
                (self._pre(k) if isinstance(k, str) else k): self._walk(v) for k, v in value.items()
            }
        return value

    def anonymize_text(self, text: str) -> str:
        return self._inner.anonymize_text(self._pre(text))

    def anonymize_value(self, value: Any) -> Any:
        return self._inner.anonymize_value(self._walk(value))


# teich's home-path patterns (``_home_path_pattern`` and ``_encoded_home_path_pattern`` in teich 0.3.8),
# used only to find candidate usernames. Whether teich actually learned one is checked by asking it.
_HOME_PATH = re.compile(
    r"(?P<prefix>(?:[A-Za-z]:)?[\\/]+(?:home|Users)[\\/]+)(?P<username>[^\\/:\s\"'<>|]+)"
    r"|(?:(?<![A-Za-z0-9])|(?<=\\n))(?P<eprefix>-(?:home|Users)-)(?P<eusername>[A-Za-z0-9._]+)"
    r"(?=$|[-\\/\s\"'])",
    re.IGNORECASE,
)
_PLACEHOLDER = re.compile(r"user[0-9]+")
_USERNAME_CHARS = re.compile(r"[A-Za-z0-9._-]{3,}")
# Account names that name a role, not a person (and common words): never replaced as bare words,
# because that would damage ordinary text (``/home/app``, "the node user") and hides no person.
_GENERIC_USERNAMES = frozenset(
    {
        "admin",
        "administrator",
        "app",
        "builder",
        "ci",
        "dev",
        "developer",
        "docker",
        "guest",
        "home",
        "node",
        "root",
        "runner",
        "ubuntu",
        "user",
        "users",
        "vscode",
    }
)


class _BareUsernameGuard:
    """Wraps an anonymizer so a username learned from a home path is replaced as a bare word too.

    :meth:`learn` scans a session's strings for home paths (``/home/NAME``, ``C:\\Users\\NAME``,
    ``-Users-NAME-``), asks the wrapped anonymizer to redact each path, and keeps the placeholder
    it assigned (``user1``) when it replaced the name. Afterwards every string that goes through
    the wrapper has that name replaced, whole word and case-insensitively, with that placeholder
    (``jdoe/fix`` becomes ``user1/fix``; ``jdoes`` and ``jdoerr`` are left alone). Only the public
    anonymizer interface is used, so it works with any teich version that maps usernames to
    ``userN``. Names shorter than three characters, characters outside ``[A-Za-z0-9._-]`` and generic
    account names (``root``, ``ubuntu``, ``app``) are skipped. A name the wrapped anonymizer did not
    learn is never touched.
    """

    def __init__(self, inner: Anonymizer) -> None:
        self._inner = inner
        self._names: dict[str, str] = {}
        self._pattern: re.Pattern[str] | None = None

    def learn(self, strings: Iterable[str]) -> None:
        for text in strings:
            lowered = text.lower()  # teich runs its home-path rules only for these words too
            if "home" not in lowered and "users" not in lowered:
                continue
            for m in _HOME_PATH.finditer(text):
                prefix = m["prefix"] or m["eprefix"]
                name = m["username"] or m["eusername"]
                key = name.lower()
                if key in self._names or not self._wanted(key):
                    continue
                out = self._inner.anonymize_text(m[0])
                placeholder = out[len(prefix) :] if out.startswith(prefix) else ""
                if _PLACEHOLDER.fullmatch(placeholder) and placeholder != key:
                    self._names[key] = placeholder
        if self._names:
            names = sorted(self._names, key=len, reverse=True)
            self._pattern = re.compile(
                r"(?<![A-Za-z0-9_])(?:"
                + "|".join(re.escape(n) for n in names)
                + r")(?![A-Za-z0-9_])",
                re.IGNORECASE,
            )

    @staticmethod
    def _wanted(key: str) -> bool:
        return (
            bool(_USERNAME_CHARS.fullmatch(key))
            and key not in _GENERIC_USERNAMES
            and not _PLACEHOLDER.fullmatch(key)  # a name that looks like a placeholder is ambiguous
        )

    def _post(self, text: str) -> str:
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda m: self._names[m[0].lower()], text)

    def _walk(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._post(value)
        if isinstance(value, list):
            return [self._walk(v) for v in value]
        if isinstance(value, dict):
            walked = {
                (self._post(k) if isinstance(k, str) else k): self._walk(v)
                for k, v in value.items()
            }
            if len(walked) != len(value):  # two keys became one: never drop a value silently
                raise ValueError("metadata keys collide after username redaction")
            return walked
        return value

    def anonymize_text(self, text: str) -> str:
        return self._post(self._inner.anonymize_text(text))

    def anonymize_value(self, value: Any) -> Any:
        return self._walk(self._inner.anonymize_value(value))


def _session_strings(session: Session) -> Iterator[str]:
    """Every string redact_session redacts, in the order it redacts them."""
    for text in (session.cwd, session.project, session.title, session.git_branch):
        if text:
            yield text
    yield from _value_strings(session.metadata)
    for msg in session.messages:
        yield msg.text
        if msg.reasoning:
            yield msg.reasoning
        for call in msg.tool_calls:
            yield call.arguments
        yield from _value_strings(msg.metadata)


def _value_strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple, set, frozenset)):
        for v in value:
            yield from _value_strings(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _value_strings(k)
            yield from _value_strings(v)


# Chat personal data that teich 0.3.8 misses and that a checksum or a trigger word identifies without
# a model: payment card numbers (Luhn), IBANs (mod 97) and an undashed SSN-style number after "SSN"
# or "social security number". Names, health details, money amounts, and addresses and phone numbers
# outside teich's trigger phrases need a model or a human and stay out of scope (#66).
_CARD = re.compile(
    r"(?<![\w.])(?:[2-6]\d{3}(?:[ -]?\d{4}){2}[ -]?\d{1,7}|3[47]\d{2}[ -]\d{6}[ -]\d{5})(?!\w|\.\d)"
)
_IBAN = re.compile(r"(?<![\w.])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?!\w)")
_SSN_UNDASHED = re.compile(
    r"(\b(?:SSN|social security(?: number)?)\b[^0-9\n]{0,20}?)(?<![\w-])(\d{9})(?![\w-]|\.\d)",
    re.IGNORECASE,
)


def _luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _iban_ok(value: str) -> bool:
    compact = value.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    return int("".join(str(int(c, 36)) for c in rearranged)) % 97 == 1


class _PiiNumbers:
    """One placeholder per number (``redacted_card_1``), kept for the life of the anonymizer."""

    def __init__(self) -> None:
        self._seen: dict[tuple[str, str], str] = {}

    def placeholder(self, kind: str, value: str) -> str:
        key = (kind, re.sub(r"[ -]", "", value).upper())
        if key not in self._seen:
            self._seen[key] = f"redacted_{kind}_{sum(k == kind for k, _ in self._seen) + 1}"
        return self._seen[key]


# Numbering per anonymizer object (by identity, so an unhashable or ``__eq__``-happy anonymizer is
# never confused with another one); an entry goes away with its anonymizer.
_PII_NUMBERS: dict[int, tuple[weakref.ref[Any], _PiiNumbers]] = {}


def _numbers_for(owner: Any) -> _PiiNumbers:
    entry = _PII_NUMBERS.get(id(owner))
    if entry is not None and entry[0]() is owner:
        return entry[1]
    numbers = _PiiNumbers()
    try:
        ref = weakref.ref(owner)
        weakref.finalize(owner, _PII_NUMBERS.pop, id(owner), None)
    except TypeError:  # not weak-referenceable: placeholders are kept per call instead
        return numbers
    _PII_NUMBERS[id(owner)] = (ref, numbers)
    return numbers


class _ChatPiiGuard:
    """Wraps an anonymizer so card numbers, IBANs and an undashed SSN after "SSN" are redacted too.

    The rules run on teich's output, so teich's own rules (a secret that contains digits, a token)
    see the original text first and these rules never break them. A card number needs 13 to 19
    digits (spaces or dashes allowed between groups), a leading digit 2 to 6 and a valid Luhn check,
    so most other long numbers are kept; an IBAN needs a valid mod-97 check. The same number gets
    the same placeholder across the session and, with a shared anonymizer, across sessions.
    """

    def __init__(self, inner: Anonymizer, owner: Any) -> None:
        self._inner = inner
        self._numbers = _numbers_for(owner)

    def _card(self, m: re.Match[str]) -> str:
        digits = re.sub(r"[ -]", "", m[0])
        if not (13 <= len(digits) <= 19) or not _luhn_ok(digits):
            return m[0]
        return self._numbers.placeholder("card", m[0])

    def _iban(self, m: re.Match[str]) -> str:
        return self._numbers.placeholder("iban", m[0]) if _iban_ok(m[0]) else m[0]

    def _ssn(self, m: re.Match[str]) -> str:
        return m[1] + self._numbers.placeholder("ssn", m[2])

    def _post(self, text: str) -> str:
        if len(text) < 9:
            return text
        text = _IBAN.sub(self._iban, text)
        text = _CARD.sub(self._card, text)
        return _SSN_UNDASHED.sub(self._ssn, text)

    def _walk(self, value: Any) -> Any:
        if isinstance(value, str):
            return self._post(value)
        if isinstance(value, list):
            return [self._walk(v) for v in value]
        if isinstance(value, dict):
            walked = {
                (self._post(k) if isinstance(k, str) else k): self._walk(v)
                for k, v in value.items()
            }
            if len(walked) != len(value):  # two keys became one: never drop a value silently
                raise ValueError("metadata keys collide after number redaction")
            return walked
        return value

    def anonymize_text(self, text: str) -> str:
        return self._post(self._inner.anonymize_text(text))

    def anonymize_value(self, value: Any) -> Any:
        return self._walk(self._inner.anonymize_value(value))


class _DuplicateKeyError(ValueError):
    pass


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise _DuplicateKeyError("duplicate key")
    return dict(pairs)


def _redact_arguments(anonymizer: Anonymizer, arguments: str) -> str:
    try:
        return _redact_arguments_structured(anonymizer, arguments)
    except RecursionError:
        # Arguments nested past the interpreter's recursion limit: json.loads, deepcopy, teich's
        # recursive anonymize_value, the equality check or json.dumps gave up. Never return the
        # original string; redact the raw text instead (the same fallback as malformed JSON).
        return anonymizer.anonymize_text(arguments)


def _redact_arguments_structured(anonymizer: Anonymizer, arguments: str) -> str:
    if not arguments:
        return arguments
    try:
        decoded = json.loads(arguments, object_pairs_hook=_reject_duplicate_keys)
    except _DuplicateKeyError:
        # json.loads keeps only the last duplicate key, so comparing the decoded value with its
        # redaction would miss secrets in the earlier, shadowed values and the original string
        # (which still contains them) would be returned. Re-encode the redacted last-wins value
        # instead: shadowed duplicates are dropped, so no original text can survive.
        try:
            decoded = json.loads(arguments)
        except ValueError:
            # Invalid JSON that also has a duplicate key before the break: plain-text fallback.
            return anonymizer.anonymize_text(arguments)
        return json.dumps(anonymizer.anonymize_value(decoded))
    except ValueError:
        return anonymizer.anonymize_text(arguments)
    redacted = anonymizer.anonymize_value(copy.deepcopy(decoded))
    if redacted == decoded:
        return arguments  # nothing to redact: keep the original formatting
    return json.dumps(redacted)


_SCALARS = (str, int, float, bool, type(None))


def _normalize_metadata(value: Any) -> Any:
    """Return ``value`` rebuilt from JSON-typed containers so teich's ``anonymize_value`` sees all of it.

    teich recurses only into ``str``, ``list`` and ``dict``; a tuple or set would pass through
    unredacted. Tuples become lists, sets become sorted lists (by ``repr`` when the members are not
    mutually orderable), dict keys other than ``str``/``int``/``float``/``bool``/``None`` become
    ``str(key)`` (teich redacts string keys), and any other non-JSON value (datetime, bytes, custom
    objects) becomes ``str(value)`` so it is redacted as text. JSON-typed input comes back equal.
    The input is never mutated, and a :class:`RecursionError` (deep or self-referential nesting)
    propagates, so nothing is returned unredacted.
    """
    if isinstance(value, _SCALARS):
        return value
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            key = k if isinstance(k, _SCALARS) else str(k)
            if key in out:
                raise ValueError(f"metadata keys collide after normalization: {key!r}")
            out[key] = _normalize_metadata(v)
        return out
    if isinstance(value, (list, tuple)):
        return [_normalize_metadata(v) for v in value]
    if isinstance(value, (set, frozenset)):
        members = [_normalize_metadata(v) for v in value]
        try:
            return sorted(members)
        except TypeError:
            return sorted(members, key=repr)
    return str(value)


def redact_session(session: Session, anonymizer: Anonymizer | None = None) -> Session:
    """Return a redacted deep copy of ``session``; the input is not mutated.

    Redacts ``cwd`` (first), ``project``, ``title``, ``git_branch``, message text (tool results
    included), ``reasoning``, tool-call arguments and ``metadata`` values. Ids, ``ToolCall.name``,
    ``harness``, ``model``, timestamps, usage, roles and boolean flags are left as they are.

    A username that teich learns from a home path anywhere in this session is also replaced where it
    stands alone (:class:`_BareUsernameGuard`); names are not carried from one session to the next.

    Text goes through :class:`_EmailPeriodGuard` first, so an email followed directly by a period,
    or next to a literal ``\\n``, ``\\r`` or ``\\t`` escape (which teich 0.3.8 misses), is replaced
    with the bare address's placeholder. teich's output then goes through :class:`_ChatPiiGuard`,
    which replaces card numbers, IBANs and an undashed SSN-style number after "SSN" with
    ``redacted_card_N``, ``redacted_iban_N`` and ``redacted_ssn_N`` (one per number).

    With ``anonymizer=None`` a fresh teich ``TraceAnonymizer`` is built per call, so placeholders
    are consistent within the session. Sharing one injected anonymizer across sessions links
    their placeholders.

    Tool-call arguments that are not valid JSON, or are nested deeper than the interpreter's recursion
    limit, are redacted as plain text, so no :class:`RecursionError` escapes and no original text
    survives. ``metadata`` values are not covered by this fallback.

    ``metadata`` (session and message) is first normalized to JSON types (see
    :func:`_normalize_metadata`): tuples become lists, sets become sorted lists, non-string keys of
    other kinds and other non-JSON values become strings, so an email inside a tuple or set is
    redacted. Two keys that collide after that raise :class:`ValueError`.

    Raises :class:`RedactionUnavailableError` if teich is needed but not installed.
    """
    base = anonymizer if anonymizer is not None else _default_anonymizer()
    anon = _BareUsernameGuard(_ChatPiiGuard(_EmailPeriodGuard(base), base))
    anon.learn(_session_strings(session))
    out = copy.deepcopy(session)

    original_cwd = session.cwd
    if out.cwd is not None:
        out.cwd = anon.anonymize_text(out.cwd)
    if out.project is not None:
        if original_cwd and out.cwd and session.project == PurePosixPath(original_cwd).name:
            out.project = PurePosixPath(out.cwd).name
        else:
            out.project = anon.anonymize_text(out.project)
    if out.title is not None:
        out.title = anon.anonymize_text(out.title)
    if out.git_branch is not None:
        out.git_branch = anon.anonymize_text(out.git_branch)
    if out.metadata:
        out.metadata = anon.anonymize_value(_normalize_metadata(out.metadata))

    for msg in out.messages:
        msg.text = anon.anonymize_text(msg.text)
        if msg.reasoning is not None:
            msg.reasoning = anon.anonymize_text(msg.reasoning)
        for call in msg.tool_calls:
            call.arguments = _redact_arguments(anon, call.arguments)
        if msg.metadata:
            msg.metadata = anon.anonymize_value(_normalize_metadata(msg.metadata))
    return out


def prepare_for_output(
    session: Session, *, redact: bool = True, anonymizer: Anonymizer | None = None
) -> Session:
    """The single output gate every writer must call.

    ``redact=True`` returns :func:`redact_session` (raising
    :class:`RedactionUnavailableError` if teich is missing; it never returns unredacted data).
    ``redact=False`` returns ``session`` unchanged and emits a ``UserWarning``.
    """
    if redact:
        return redact_session(session, anonymizer)
    warnings.warn(_DISABLED_WARNING, UserWarning, stacklevel=2)
    return session
