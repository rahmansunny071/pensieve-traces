"""Redaction tests. Synthetic data only; key shapes are assembled at runtime from fragments."""

from __future__ import annotations

import copy
import json
import re
import sys
import types
import warnings
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

import pensieve_traces
from pensieve_traces import (
    RedactionUnavailableError,
    Session,
    ToolCall,
    prepare_for_output,
    redact_session,
)
from pensieve_traces._version import install_command

FIXTURE = Path(__file__).parent / "fixtures" / "redact" / "secrets_session.json"

# Realistic key shapes, built from fragments so no committed file contains one.
SECRETS = {
    "GH_TOKEN": "gh" + "p_" + "R7kQ2vXm9LpT4wZs1NdB6yHcJ8aF3eUoG5tY",
    "ANT_KEY": "sk-" + "ant-" + "api03-" + "Xt9QmZ4vL2pRk7WnB1dHs6YcJ3aFeUoG8TyN5qMw0xKzVb",
    "AWS_KEY": "AK" + "IA" + "Q7XM2VK9LPT4WZS1",
}


def load_session() -> Session:
    text = FIXTURE.read_text()
    for name, value in SECRETS.items():
        text = text.replace("{" + name + "}", value)
    return Session.from_json(text)


class StubAnonymizer:
    """Stateful stub: counts mapped values and injects JSON-hostile characters."""

    def __init__(self) -> None:
        self.map: dict[str, str] = {}
        self.seen_values: list[Any] = []

    def anonymize_text(self, text: str) -> str:
        out = text
        for secret in ("jdoe", *SECRETS.values()):
            if secret in out:
                token = self.map.setdefault(secret, f'<R{len(self.map)}"\\>')
                out = out.replace(secret, token)
        return out

    def anonymize_value(self, value: Any) -> Any:
        self.seen_values.append(value)
        if isinstance(value, str):
            return self.anonymize_text(value)
        if isinstance(value, list):
            return [self.anonymize_value(v) for v in value]
        if isinstance(value, dict):
            return {k: self.anonymize_value(v) for k, v in value.items()}
        return value


def test_stub_sees_every_field_and_input_is_not_mutated():
    session = load_session()
    before = session.to_dict()
    stub = StubAnonymizer()
    out = redact_session(session, stub)

    assert session.to_dict() == before
    assert out is not session
    dumped = out.to_json()
    assert "jdoe" not in dumped
    for secret in SECRETS.values():
        assert secret not in dumped
    assert out.messages[0].metadata != session.messages[0].metadata
    assert out.metadata != session.metadata
    assert out.title != session.title and "jdoe" not in out.title
    # same input -> same placeholder (stateful, one instance for the session)
    assert out.messages[0].text.count("<R") == 2
    assert len(stub.map) == len({v for v in stub.map.values()})

    # untouched fields
    for a, b in zip(session.messages, out.messages):
        assert (a.id, a.parent_id, a.tool_call_id, a.request_id, a.model, a.usage, a.role) == (
            b.id,
            b.parent_id,
            b.tool_call_id,
            b.request_id,
            b.model,
            b.usage,
            b.role,
        )
        assert [(c.id, c.name) for c in a.tool_calls] == [(c.id, c.name) for c in b.tool_calls]
        assert (a.is_sidechain, a.is_meta, a.is_error) == (b.is_sidechain, b.is_meta, b.is_error)
    assert (out.id, out.harness, out.started_at) == (
        session.id,
        session.harness,
        session.started_at,
    )


def test_arguments_stay_valid_json_even_when_stub_injects_quotes_and_backslashes():
    session = load_session()
    session.messages[1].tool_calls[0].arguments = json.dumps({"command": "cat /Users/jdoe/x"})
    out = redact_session(session, StubAnonymizer())
    for call in out.messages[1].tool_calls:
        json.loads(call.arguments)
    assert "jdoe" not in out.messages[1].tool_calls[0].arguments


def test_unchanged_arguments_keep_original_formatting():
    session = load_session()
    raw = '{"a":   1,\n "b": "plain"}'
    session.messages[1].tool_calls[0].arguments = raw
    out = redact_session(session, StubAnonymizer())
    assert out.messages[1].tool_calls[0].arguments == raw


def test_non_json_arguments_fall_back_to_text():
    session = load_session()
    session.messages[1].tool_calls[0].arguments = "not json jdoe"
    out = redact_session(session, StubAnonymizer())
    assert "jdoe" not in out.messages[1].tool_calls[0].arguments


def _deep_args(secret: str, *, levels: int | None = None) -> str:
    n = levels if levels is not None else sys.getrecursionlimit() * 5
    return '{"a":' * n + json.dumps(secret) + "}" * n


def test_deeply_nested_arguments_fall_back_to_text_and_stay_redacted():
    secret = SECRETS["GH_TOKEN"]
    raw = _deep_args(secret)
    assert raw.count("{") > sys.getrecursionlimit()
    out = _args_out(raw)
    assert secret not in out
    assert out != raw


def test_deeply_nested_arguments_via_prepare_for_output():
    secret = SECRETS["ANT_KEY"]
    session = load_session()
    session.messages[1].tool_calls[0].arguments = _deep_args(secret)
    out = prepare_for_output(session, anonymizer=StubAnonymizer())
    assert secret not in out.to_json()


def test_deeply_nested_arguments_with_a_duplicate_key_do_not_leak():
    secret = SECRETS["AWS_KEY"]
    n = sys.getrecursionlimit() * 5
    raw = '{"k": "' + secret + '", "k": ' + '{"a":' * n + '"x"' + "}" * n + "}"
    assert secret not in _args_out(raw)


def test_shallow_nesting_still_redacts_structurally():
    secret = SECRETS["GH_TOKEN"]
    out = _args_out(_deep_args(secret, levels=20))
    assert secret not in out
    json.loads(out)


def _args_out(raw: str) -> str:
    session = load_session()
    session.messages[1].tool_calls[0].arguments = raw
    return redact_session(session, StubAnonymizer()).messages[1].tool_calls[0].arguments


def test_duplicate_json_keys_do_not_leak_shadowed_values():
    leaky = "cat /Users/jdoe/.env; echo " + SECRETS["GH_TOKEN"] + " jdoe@vexlor-mail.io"
    raw = f'{{"command": {json.dumps(leaky)}, "command": "ls"}}'
    out = _args_out(raw)
    json.loads(out)
    assert "jdoe" not in out and SECRETS["GH_TOKEN"] not in out


def test_nested_duplicate_json_keys_do_not_leak():
    aws = SECRETS["AWS_KEY"]
    raw = f'{{"a": {{"k": "jdoe", "k": "ok"}}, "b": [{{"x": "{aws}", "x": 1}}]}}'
    out = _args_out(raw)
    json.loads(out)
    assert "jdoe" not in out and SECRETS["AWS_KEY"] not in out


def test_git_branch_is_redacted():
    session = load_session()
    assert "jdoe" in (session.git_branch or "")
    out = redact_session(session, StubAnonymizer())
    assert out.git_branch is not None and "jdoe" not in out.git_branch


@pytest.mark.parametrize("cwd", ["/Users/jdoe/", "/Users/jdoe"])
def test_project_redacted_with_or_without_trailing_slash(cwd):
    session = Session(id="s", cwd=cwd, project="jdoe")
    out = redact_session(session, StubAnonymizer())
    assert out.project is not None and "jdoe" not in out.project
    assert out.cwd is not None and "jdoe" not in out.cwd
    assert out.project == PurePosixPath(out.cwd).name


@pytest.mark.parametrize(
    "raw",
    [
        '{"x":{"k":1,"k":2},"cmd":"echo jdoe@vexlor-mail.io',
        '{"a":1,"a":2,"m":"jdoe@vexlor-mail.io"} x',
    ],
)
def test_malformed_arguments_with_duplicate_key_fall_back_to_text(raw):
    out = _args_out(raw)
    assert "jdoe" not in out


def test_project_follows_redacted_cwd_basename():
    session = load_session()
    out = redact_session(session, StubAnonymizer())
    assert out.cwd is not None and out.project is not None
    assert out.project == out.cwd.rsplit("/", 1)[-1]


def _install_fake_teich(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    instances: list[Any] = []

    class FakeTraceAnonymizer(StubAnonymizer):
        def __init__(self) -> None:
            super().__init__()
            instances.append(self)

    fake = types.ModuleType("teich.anonymize")
    fake.TraceAnonymizer = FakeTraceAnonymizer  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "teich", types.ModuleType("teich"))
    monkeypatch.setitem(sys.modules, "teich.anonymize", fake)
    return instances


def test_default_path_builds_a_fresh_anonymizer_per_call(monkeypatch):
    instances = _install_fake_teich(monkeypatch)
    session = load_session()
    redact_session(session)
    redact_session(session)
    assert len(instances) == 2 and instances[0] is not instances[1]


def test_missing_teich_raises_with_hint_and_cause(monkeypatch):
    monkeypatch.setitem(sys.modules, "teich", None)
    monkeypatch.setitem(sys.modules, "teich.anonymize", None)
    with pytest.raises(RedactionUnavailableError) as info:
        redact_session(load_session())
    assert install_command("redact") in str(info.value)
    assert "git+https://github.com/rahmansunny071/pensieve-traces" in str(info.value)
    assert isinstance(info.value, ImportError)
    assert isinstance(info.value.__cause__, ImportError)


def test_prepare_for_output_redacts_by_default():
    out = prepare_for_output(load_session(), anonymizer=StubAnonymizer())
    assert "jdoe" not in out.to_json()


def test_prepare_for_output_without_teich_raises(monkeypatch):
    monkeypatch.setitem(sys.modules, "teich", None)
    monkeypatch.setitem(sys.modules, "teich.anonymize", None)
    with pytest.raises(RedactionUnavailableError):
        prepare_for_output(load_session())


def test_prepare_for_output_opt_out_warns_and_returns_same_session():
    session = load_session()
    with pytest.warns(UserWarning) as record:
        out = prepare_for_output(session, redact=False)
    assert out is session
    assert str(record[0].message) == (
        "Redaction disabled: output may contain secrets, emails and local paths."
    )


def test_prepare_for_output_redact_true_does_not_warn():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        prepare_for_output(load_session(), anonymizer=StubAnonymizer())


def test_public_exports():
    for name in ("redact_session", "prepare_for_output", "RedactionUnavailableError"):
        assert name in pensieve_traces.__all__


# -- real teich (skipped unless the `redact` extra is installed) ---------------------------


@pytest.fixture
def real_session() -> Session:
    pytest.importorskip("teich.anonymize")
    return load_session()


def test_real_teich_redacts_fixture(real_session):
    out = redact_session(real_session)
    dumped = out.to_json()
    for secret in SECRETS.values():
        assert secret not in dumped
    assert "jdoe" not in dumped
    assert "vexlor-mail.io" not in dumped
    assert out.cwd is not None and "jdoe" not in out.cwd
    assert out.project is not None and "jdoe" not in out.project
    assert out.git_branch is not None and "vexlor-mail.io" not in out.git_branch
    assert out.git_branch != real_session.git_branch


def test_real_teich_arguments(real_session):
    out = redact_session(real_session)
    calls = out.messages[1].tool_calls
    for call in calls:
        json.loads(call.arguments)
    # email after an escaped newline
    assert "jdoe@vexlor-mail.io" not in calls[0].arguments
    # password=... inside a JSON string
    assert "Zq8vT3mXk91pLw" not in calls[1].arguments
    # numeric secret value under a key-aware name
    assert "7340192856" not in calls[2].arguments


def test_real_teich_deeply_nested_arguments(real_session):
    secret = SECRETS["GH_TOKEN"]
    real_session.messages[1].tool_calls[0].arguments = _deep_args(secret)
    out = redact_session(real_session)
    assert secret not in out.to_json()


def test_real_teich_placeholders_are_consistent(real_session):
    out = redact_session(real_session)
    email = real_session.metadata["contact"]
    assert email == "jdoe@vexlor-mail.io"
    placeholder = out.metadata["contact"]
    assert placeholder != email
    assert placeholder in out.title
    assert placeholder in out.messages[0].text
    assert placeholder in out.messages[0].metadata["note"]


def test_real_teich_project_with_trailing_slash_cwd(real_session):
    out = redact_session(Session(id="s", cwd="/Users/jdoe/", project="jdoe"))
    assert out.cwd is not None and "jdoe" not in out.cwd
    assert out.project is not None and "jdoe" not in out.project
    assert out.project == PurePosixPath(out.cwd).name


@pytest.mark.parametrize(
    "raw",
    [
        '{"x":{"k":1,"k":2},"cmd":"echo jdoe@vexlor-mail.io',
        '{"a":1,"a":2,"m":"jdoe@vexlor-mail.io"} x',
    ],
)
def test_real_teich_malformed_arguments_with_duplicate_key(real_session, raw):
    real_session.messages[1].tool_calls[0].arguments = raw
    out = redact_session(real_session).messages[1].tool_calls[0].arguments
    assert "jdoe@vexlor-mail.io" not in out


_TRAIL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+'-]*@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*")


class FakeTeich:
    """Mimics teich 0.3.8: lower-cased address map, ``@example.com`` left alone, and no match
    when the address is followed by a period, or sits in a whitespace-delimited segment with a
    backslash (the bugs the guard compensates for)."""

    def __init__(self) -> None:
        self.map: dict[str, str] = {}

    def anonymize_text(self, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            start = max(text.rfind(c, 0, m.start()) for c in " \t\r\n\"'<>")
            ends = [i for i in (text.find(c, m.end()) for c in " \t\r\n\"'<>") if i >= 0]
            if "\\" in text[start + 1 : min(ends) if ends else len(text)]:
                return m[0]
            if text[m.end() : m.end() + 1] == "." and not text[m.end() + 1 : m.end() + 2].isalnum():
                return m[0]
            addr = m[0].lower()
            if addr.endswith("@example.com"):
                return m[0]
            return self.map.setdefault(addr, f"redacted-user{len(self.map) + 1}@example.com")

        return _TRAIL.sub(sub, text)

    def anonymize_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.anonymize_text(value)
        if isinstance(value, list):
            return [self.anonymize_value(v) for v in value]
        if isinstance(value, dict):
            return {self.anonymize_text(k): self.anonymize_value(v) for k, v in value.items()}
        return value


ADDR = "sam.lee@vexlor-mail.invalid"


def _session_with(*texts: str) -> Session:
    s = load_session()
    s.messages = s.messages[:1]
    s.messages[0].tool_calls = []
    s.messages[0].metadata = {}
    s.messages[0].reasoning = None
    s.metadata = {}
    s.title = s.cwd = s.project = s.git_branch = None
    s.messages[0].text = " ||| ".join(texts)
    return s


def test_fake_alone_misses_the_trailing_period_like_teich():
    assert FakeTeich().anonymize_text(f"mail {ADDR}.") == f"mail {ADDR}."


@pytest.mark.parametrize(
    "tail",
    [
        ".",
        ".)",
        '."',
        ".\u201d",
        ".\u2019",
        ".`",
        ".*",
        ".|",
        ".<br>",
        "..",
        ".\n",
        ".  next",
        "!",
        "?",
    ],
)
def test_email_followed_by_period_gets_bare_placeholder(tail):
    fake = FakeTeich()
    out = redact_session(_session_with(f"a {ADDR}{tail} x", f"b {ADDR} c"), fake).messages[0].text
    placeholder = fake.map[ADDR]
    assert ADDR not in out
    assert out == f"a {placeholder}{tail} x ||| b {placeholder} c"


def test_email_at_end_of_text_and_other_cases():
    fake = FakeTeich()
    out = (
        redact_session(
            _session_with(f"end {ADDR}.", "o'brien@x.invalid.", "SAM.LEE@VEXLOR-MAIL.INVALID."),
            fake,
        )
        .messages[0]
        .text
    )
    assert "vexlor" not in out.lower() and "brien" not in out
    assert out.count(fake.map[ADDR]) == 2  # lower-cased map: upper-case form shares it


def test_domain_continuation_and_plain_periods_are_left_alone_by_the_guard():
    fake = FakeTeich()
    # the guard must not touch these: no address, or a domain that continues past the period
    # (a@b.invalid.com is teich's to match). me@example.com. is an address followed by a period;
    # the guard hands it to the fake, which leaves @example.com alone, so the text is unchanged.
    text = "v1.2. See file.txt. Mail me@example.com. or a@b.invalid.com"
    out = redact_session(_session_with(text), fake).messages[0].text
    assert out == text.replace("a@b.invalid.com", fake.map["a@b.invalid.com"])
    assert set(fake.map) == {"a@b.invalid.com"}


def test_guard_leaves_assignments_and_non_teich_candidates_to_the_anonymizer():
    fake = FakeTeich()
    # "=" is legal in teich's local part, so the candidate would be "key=sam@...": skip it, or a
    # secret like password=P@ssw0rd.!x would only be redacted in part.
    # f"{ADDR}..x": the period run is followed by a letter, so it is not a boundary (teich's own
    # lookahead rejects "." too); backtracking to one period must not make it one.
    for text in (
        f"key={ADDR}.",
        "password=P@ssw0rd.!Abc9",
        "x@y.in1.",
        "x@localhost.",
        f"{ADDR}..x",
    ):
        out = redact_session(_session_with(text), fake).messages[0].text
        assert out == text, text
    assert fake.map == {}


def test_trailing_period_email_in_every_field_and_arguments():
    fake = FakeTeich()
    s = _session_with(f"t {ADDR}.")
    s.title = f"title {ADDR}."
    s.messages[0].reasoning = f"r {ADDR}."
    s.metadata = {"k": [f"{ADDR}."], f"key {ADDR}.": "v"}
    s.messages[0].metadata = {"m": f"{ADDR}."}
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=json.dumps({"cmd": f"echo {ADDR}."}))
    ]
    before = s.to_dict()
    out = redact_session(s, fake)
    assert s.to_dict() == before
    assert ADDR not in out.to_json()
    assert set(fake.map) == {ADDR}


def test_placeholder_shared_across_sessions_with_one_anonymizer():
    fake = FakeTeich()
    a = redact_session(_session_with(f"x {ADDR}."), fake).messages[0].text
    b = redact_session(_session_with(f"y {ADDR} z"), fake).messages[0].text
    assert a.split()[1] == f"{fake.map[ADDR]}."
    assert b.split()[1] == fake.map[ADDR]


def test_value_keys_not_rewritten_without_an_email_period():
    seen: list[Any] = []

    class Spy(FakeTeich):
        def anonymize_value(self, value: Any) -> Any:
            seen.append(value)
            return super().anonymize_value(value)

    s = _session_with("plain")
    s.metadata = {"password": "p", "nested": {"data": "d"}}
    redact_session(s, Spy())
    assert seen[0] == {"password": "p", "nested": {"data": "d"}}


def test_fake_alone_misses_an_address_next_to_a_literal_escape_like_teich():
    for text in (f"a\\n{ADDR}", f"{ADDR}\\n b", f"x\\t{ADDR}"):
        assert FakeTeich().anonymize_text(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "mail {a}\\n",  # the issue's truncated-JSON shape
        "a\\n{a}",
        "a\\n{a}\\nb",
        "x\\t{a} y",
        "{a}\\t",
        "a\\r\\n{a}",
        "a\\\\n{a}",  # escaped backslash, then n
        "a\\n{a}.",
        "{a}.\\n",
        "a\\n{a} b {a}",
    ],
)
def test_email_next_to_a_literal_escape_is_redacted_and_escape_kept(text):
    fake = FakeTeich()
    out = redact_session(_session_with(text.format(a=ADDR)), fake).messages[0].text
    assert ADDR not in out
    assert out == text.format(a=fake.map[ADDR])  # one placeholder, everything else byte-identical


def test_email_with_and_without_escape_share_one_placeholder():
    fake = FakeTeich()
    out = redact_session(_session_with(f"{ADDR} x", f"a\\n{ADDR}", f"{ADDR}\\n"), fake)
    assert len(fake.map) == 1
    assert out.messages[0].text.count(fake.map[ADDR]) == 3


def test_text_without_such_an_email_is_unchanged_byte_for_byte():
    fake = FakeTeich()
    text = (
        r"C:\new\tools\a.txt C:\temp\jdoe@host.invalid x\ny \t z "
        r"password=P@ssw0rd.!x\n a@b\n"
    )
    out = redact_session(_session_with(text), fake).messages[0].text
    assert out == text
    assert fake.map == {}


def test_escape_email_in_every_field_and_arguments():
    fake = FakeTeich()
    truncated = '{"command": "mail ' + ADDR + "\\n"
    s = _session_with(f"t\\n{ADDR}")
    s.title = f"title\\n{ADDR}"
    s.messages[0].reasoning = f"r {ADDR}\\n"
    s.metadata = {"k": [f"a\\t{ADDR}"], f"key\\n{ADDR}": "v"}
    s.messages[0].metadata = {"m": f"{ADDR}\\n"}
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=truncated),
        # valid JSON whose string value holds a literal backslash-n after json.loads
        ToolCall(id="c2", name="Bash", arguments=json.dumps({"cmd": f"echo\\n{ADDR}"})),
    ]
    before = s.to_dict()
    out = redact_session(s, fake)
    assert s.to_dict() == before
    assert ADDR not in out.to_json()
    assert set(fake.map) == {ADDR}
    assert out.messages[0].tool_calls[0].arguments == truncated.replace(ADDR, fake.map[ADDR])


def test_real_teich_email_next_to_a_literal_escape():
    pytest.importorskip("teich.anonymize")
    from teich.anonymize import TraceAnonymizer

    addr = "jdoe@vexlor-mail.invalid"
    anon = TraceAnonymizer()
    placeholder = anon.anonymize_text(addr)
    assert placeholder != addr
    truncated = '{"command": "mail ' + addr + "\\n"
    for text in (f"a\\n{addr}", f"{addr}\\n", f"x\\t{addr}.", f"a\\r\\n{addr}\\nb"):
        out = redact_session(_session_with(text), anon).messages[0].text
        assert out == text.replace(addr, placeholder)
    s = _session_with("plain")
    s.messages[0].tool_calls = [ToolCall(id="c1", name="Bash", arguments=truncated)]
    out = redact_session(s, anon)
    assert out.messages[0].tool_calls[0].arguments == truncated.replace(addr, placeholder)
    keep = r"C:\new\tools\a.txt and C:\temp\jdoe@host.invalid"
    assert redact_session(_session_with(keep), anon).messages[0].text == keep


def test_escape_then_address_dot_key_assignment_is_left_to_the_anonymizer():
    # "addr.password=secret": the key reads as part of the domain; hiding it behind a placeholder
    # would stop teich's assignment rules from seeing a sensitive key name.
    fake = FakeTeich()
    text = "x\\n" + ADDR + ".password=hunter2xyz"
    out = redact_session(_session_with(text), fake).messages[0].text
    assert out == text
    assert fake.map == {}


# -- metadata normalization (#25) -----------------------------------------------------------
# teich recurses only into str, list and dict, so tuples, sets and non-JSON values in metadata
# are normalized to JSON types first. Synthetic values only.

NORM_EMAIL = "jdoe@vexlor-mail.io"


def _norm_session(session_meta: dict[str, Any], message_meta: dict[str, Any]) -> Session:
    s = load_session()
    s.metadata = session_meta
    s.messages = s.messages[:1]
    s.messages[0].metadata = message_meta
    return s


def _norm_metadata() -> tuple[dict[str, Any], dict[str, Any]]:
    import datetime

    session_meta = {
        "a": (NORM_EMAIL,),
        "b": {"inner": ("x", (NORM_EMAIL, 1)), "keep": 3},
        "c": {"sam.lee@vexlor-mail.io", NORM_EMAIL},
        "d": frozenset({NORM_EMAIL}),
        "e": datetime.datetime(2026, 1, 2, 3, 4, 5),
        "f": f"contact {NORM_EMAIL}".encode(),
        ("t", "k"): "tuple key",
    }
    message_meta = {"m": (NORM_EMAIL, [(NORM_EMAIL,)]), "n": {NORM_EMAIL}}
    return session_meta, message_meta


def test_normalize_stub_redacts_tuples_sets_and_non_json_values():
    session_meta, message_meta = _norm_metadata()
    s = _norm_session(session_meta, message_meta)
    out = redact_session(s, StubAnonymizer())
    dumped = out.to_json()
    assert "jdoe" not in dumped
    assert isinstance(out.metadata["a"], list) and len(out.metadata["a"]) == 1
    assert out.metadata["b"]["keep"] == 3
    assert isinstance(out.metadata["c"], list) and len(out.metadata["c"]) == 2
    assert isinstance(out.metadata["d"], list)
    assert out.metadata["e"] == "2026-01-02 03:04:05"
    assert isinstance(out.metadata["f"], str)
    assert all(isinstance(k, str) for k in out.metadata)
    assert isinstance(out.messages[0].metadata["m"][1][0], list)
    json.loads(dumped)  # everything is JSON typed now


def test_normalize_does_not_mutate_the_input_session():
    session_meta, message_meta = _norm_metadata()
    s = _norm_session(session_meta, message_meta)
    snapshot = copy.deepcopy((s.metadata, s.messages[0].metadata))
    redact_session(s, StubAnonymizer())
    assert s.metadata == snapshot[0]
    assert s.messages[0].metadata == snapshot[1]
    assert isinstance(s.metadata["a"], tuple)
    assert isinstance(s.metadata["c"], set)
    assert isinstance(s.messages[0].metadata["m"], tuple)


def test_normalize_sets_are_sorted_lists_even_with_mixed_members():
    out = redact_session(
        _norm_session({"s": {3, 1, 2}, "mixed": {"b", 2, "a", None}}, {}), StubAnonymizer()
    )
    assert out.metadata["s"] == [1, 2, 3]
    assert len(out.metadata["mixed"]) == 4
    again = redact_session(_norm_session({"mixed": {None, "a", 2, "b"}}, {}), StubAnonymizer())
    assert again.metadata["mixed"] == out.metadata["mixed"]


def test_normalize_json_typed_metadata_gives_the_same_result_as_before():
    meta = {
        "contact": f"mail {NORM_EMAIL} now",
        "n": [1, 2.5, True, None, {"deep": [f"jdoe {NORM_EMAIL}", {"k": "v"}]}],
        3: "int key",
    }
    s = _norm_session(meta, {"x": [{"y": NORM_EMAIL}]})
    spy = StubAnonymizer()
    out = redact_session(s, spy)
    assert spy.seen_values[0] == meta  # the anonymizer sees the equal, JSON-typed value
    assert list(spy.seen_values[0]) == list(meta)  # key order kept
    ref = StubAnonymizer()
    expected = ref.anonymize_value(copy_of(meta))
    assert out.metadata == expected
    assert out.messages[0].metadata == StubAnonymizer().anonymize_value({"x": [{"y": NORM_EMAIL}]})


def copy_of(value: Any) -> Any:
    import copy

    return copy.deepcopy(value)


def test_normalize_key_collision_raises_instead_of_dropping_data():
    class K:
        def __str__(self) -> str:
            return "dup"

    s = _norm_session({"dup": "a", K(): "b"}, {})
    with pytest.raises(ValueError, match="collide"):
        redact_session(s, StubAnonymizer())


def test_normalize_recursion_error_propagates_instead_of_returning_unredacted():
    loop: list[Any] = [NORM_EMAIL]
    loop.append(loop)
    s = _norm_session({"loop": loop}, {})
    with pytest.raises(RecursionError):
        redact_session(s, StubAnonymizer())
    deep: Any = NORM_EMAIL
    for _ in range(sys.getrecursionlimit() * 2):
        deep = (deep,)
    with pytest.raises(RecursionError):
        redact_session(_norm_session({}, {"deep": deep}), StubAnonymizer())


def test_normalize_prepare_for_output_covers_tuples():
    s = _norm_session({"a": (NORM_EMAIL,)}, {})
    out = prepare_for_output(s, anonymizer=StubAnonymizer())
    assert "jdoe" not in out.to_json()


def test_real_teich_normalizes_tuples_sets_and_non_json_values(real_session):
    session_meta, message_meta = _norm_metadata()
    s = _norm_session(session_meta, message_meta)
    snapshot = copy.deepcopy((s.metadata, s.messages[0].metadata))
    out = redact_session(s)
    dumped = out.to_json()
    assert "vexlor-mail.io" not in dumped
    assert "jdoe" not in dumped
    assert isinstance(out.metadata["a"], list) and "@" in out.metadata["a"][0]
    assert isinstance(out.metadata["c"], list) and len(out.metadata["c"]) == 2
    assert isinstance(out.messages[0].metadata["m"], list)
    assert s.metadata == snapshot[0] and s.messages[0].metadata == snapshot[1]


def test_real_teich_json_typed_metadata_unchanged_by_normalization(real_session):
    pytest.importorskip("teich.anonymize")
    from teich.anonymize import TraceAnonymizer

    meta = {"k": [f"mail {NORM_EMAIL}", {"n": 1, "ok": True}], "plain": "text"}
    s = _norm_session(copy_of(meta), {})
    out = redact_session(s)
    ref = TraceAnonymizer()
    # reference: the guard-free teich result for a value that has no trailing-period email
    assert out.metadata == ref.anonymize_value(copy_of(meta))


def test_real_teich_redacts_an_email_inside_a_tuple_key(real_session):
    s = _norm_session({("t", NORM_EMAIL): "v"}, {})
    out = redact_session(s)
    assert "vexlor-mail.io" not in out.to_json()
    assert list(s.metadata) == [("t", NORM_EMAIL)]


# --- bare usernames learned from home paths (#23) ---


class UserTeich:
    """Mimics teich's username handling: a name is replaced only inside a home path, and is
    numbered ``user1``, ``user2`` ... in the order learned (case-insensitive, as teich keys it)."""

    _PATH = re.compile(
        r"(?P<prefix>(?:[A-Za-z]:)?[\\/]+(?:home|Users)[\\/]+)(?P<name>[^\\/:\s\"'<>|]+)"
    )
    _SKIP = ("public", "shared", "default")

    def __init__(self) -> None:
        self.map: dict[str, str] = {}

    def anonymize_text(self, text: str) -> str:
        def sub(m: re.Match[str]) -> str:
            name = m["name"].lower()
            if name in self._SKIP:
                return m[0]
            return m["prefix"] + self.map.setdefault(name, f"user{len(self.map) + 1}")

        return self._PATH.sub(sub, text)

    def anonymize_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.anonymize_text(value)
        if isinstance(value, list):
            return [self.anonymize_value(v) for v in value]
        if isinstance(value, dict):
            return {self.anonymize_text(k): self.anonymize_value(v) for k, v in value.items()}
        return value


def _user_session() -> Session:
    s = _session_with("whoami: jdoe")
    s.cwd = "/Users/jdoe/app"
    s.git_branch = "jdoe/fix"
    return s


def test_user_fake_alone_keeps_the_bare_name_like_teich():
    fake = UserTeich()
    assert fake.anonymize_text("jdoe/fix") == "jdoe/fix"
    assert fake.anonymize_text("/Users/jdoe/x") == "/Users/user1/x"


def test_bare_username_replaced_in_branch_and_text_with_the_path_placeholder():
    out = redact_session(_user_session(), UserTeich())
    assert out.cwd == "/Users/user1/app"
    assert out.git_branch == "user1/fix"
    assert out.messages[0].text == "whoami: user1"


def test_bare_username_is_whole_word_only():
    s = _user_session()
    s.messages[0].text = "jdoe jdoes jdoerr xjdoe jdoe_ 1jdoe (jdoe) jdoe/fix jdoe. JDoe"
    out = redact_session(s, UserTeich()).messages[0].text
    assert out == "user1 jdoes jdoerr xjdoe jdoe_ 1jdoe (user1) user1/fix user1. user1"


def test_bare_username_in_every_field_and_arguments():
    s = _user_session()
    s.title = "fix for jdoe"
    s.messages[0].reasoning = "jdoe asked"
    s.metadata = {"owner": ["jdoe"], "jdoe": "v"}
    s.messages[0].metadata = {"who": "jdoe"}
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=json.dumps({"cmd": "chown jdoe x"})),
        ToolCall(id="c2", name="Bash", arguments='{"cmd": "echo jdoe\\n'),  # truncated JSON
        ToolCall(id="c3", name="Bash", arguments="not json, ask jdoe"),
    ]
    before = s.to_dict()
    out = redact_session(s, UserTeich())
    assert s.to_dict() == before
    assert "jdoe" not in out.to_json()
    assert json.loads(out.messages[0].tool_calls[0].arguments) == {"cmd": "chown user1 x"}
    assert out.messages[0].tool_calls[1].arguments == '{"cmd": "echo user1\\n'
    assert out.messages[0].tool_calls[2].arguments == "not json, ask user1"
    assert out.metadata == {"owner": ["user1"], "user1": "v"}


def test_usernames_learned_from_paths_anywhere_in_the_session():
    s = _session_with("see C:\\Users\\Sam.Lee\\proj and /home/ana-b/x, then ask Sam.Lee or ana-b")
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=json.dumps({"cmd": "ls /Users/kim_r/a; id kim_r"}))
    ]
    s.git_branch = "sam.lee/topic"
    fake = UserTeich()
    out = redact_session(s, fake)
    assert set(fake.map) == {"sam.lee", "ana-b", "kim_r"}
    p = fake.map
    assert out.messages[0].text == (
        f"see C:\\Users\\{p['sam.lee']}\\proj and /home/{p['ana-b']}/x, "
        f"then ask {p['sam.lee']} or {p['ana-b']}"
    )
    assert json.loads(out.messages[0].tool_calls[0].arguments) == {
        "cmd": f"ls /Users/{p['kim_r']}/a; id {p['kim_r']}"
    }
    assert out.git_branch == f"{p['sam.lee']}/topic"


def test_bare_username_not_replaced_without_a_home_path_or_for_generic_and_short_names():
    s = _session_with(
        "jdoe root ubuntu al app and /home/root/x /home/ubuntu/y /home/al/z /home/app"
    )
    out = redact_session(s, UserTeich()).messages[0].text
    assert out.startswith("jdoe root ubuntu al app and ")  # jdoe never seen in a home path
    assert out.count("user") == 4  # the four home paths were still redacted by the anonymizer


def test_names_the_anonymizer_skips_are_not_replaced():
    s = _session_with("/Users/Public/x and Public and shared")
    s.messages[0].text = "/Users/Public/x and Public and /Users/shared/z shared"
    assert redact_session(s, UserTeich()).messages[0].text == s.messages[0].text


def test_encoded_project_dir_name_teaches_the_username():
    s = _session_with("dir -Users-jdoe-app and jdoe")

    class Enc(UserTeich):
        def anonymize_text(self, text: str) -> str:
            return re.sub(
                r"(-(?:Users|home)-)([A-Za-z0-9._]+)",
                lambda m: m[1] + self.map.setdefault(m[2].lower(), f"user{len(self.map) + 1}"),
                super().anonymize_text(text),
            )

    fake = Enc()
    assert redact_session(s, fake).messages[0].text == "dir -Users-user1-app and user1"


def test_one_placeholder_per_session_with_a_shared_anonymizer():
    fake = UserTeich()
    a = redact_session(_user_session(), fake)
    b = _session_with("whoami: jdoe")
    b.cwd = "/home/jdoe/other"
    b = redact_session(b, fake)
    assert a.git_branch == "user1/fix"
    assert b.cwd == "/home/user1/other"
    assert b.messages[0].text == "whoami: user1"


def test_anonymizers_without_username_mapping_leave_bare_names_alone():
    out = redact_session(_user_session(), FakeTeich())
    assert out.git_branch == "jdoe/fix"
    assert out.cwd == "/Users/jdoe/app"


def test_real_teich_replaces_bare_usernames_with_the_path_placeholder():
    pytest.importorskip("teich.anonymize")
    from teich.anonymize import TraceAnonymizer

    s = _user_session()
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=json.dumps({"cmd": "whoami # jdoe, not jdoes"}))
    ]
    s.messages[0].text = "whoami: jdoe\njdoerr jdoes"
    anon = TraceAnonymizer()
    placeholder = anon.anonymize_text("/Users/jdoe").rsplit("/", 1)[1]
    assert re.fullmatch(r"user\d+", placeholder)
    out = redact_session(s, anon)
    assert out.cwd == f"/Users/{placeholder}/app"
    assert out.git_branch == f"{placeholder}/fix"
    assert out.messages[0].text == f"whoami: {placeholder}\njdoerr jdoes"
    assert json.loads(out.messages[0].tool_calls[0].arguments) == {
        "cmd": f"whoami # {placeholder}, not jdoes"
    }


def test_real_teich_generic_and_unseen_names_are_untouched():
    pytest.importorskip("teich.anonymize")
    s = _session_with("root ubuntu public jdoe")
    s.cwd = "/home/ubuntu/work"
    s.messages[0].text += " /Users/Public/x"
    out = redact_session(s).messages[0].text
    assert out.startswith("root ubuntu public jdoe")


def test_username_learned_from_a_path_in_tuple_metadata():
    s = _session_with("whoami: jdoe")
    s.metadata = {"paths": ("/Users/jdoe/app",)}
    assert redact_session(s, UserTeich()).messages[0].text == "whoami: user1"


def test_bare_username_skips_non_ascii_and_placeholder_like_names_and_checks_key_collisions():
    s = _session_with("jose josé user2 jdoe")
    s.cwd = "/home/josé/x"
    s.git_branch = "/home/user2/y"
    out = redact_session(s, UserTeich())
    assert out.messages[0].text == "jose josé user2 jdoe"  # jdoe never seen in a path

    s = _session_with("x")
    s.cwd = "/Users/jdoe/app"
    s.metadata = {"jdoe": 1, "JDoe": 2}
    with pytest.raises(ValueError, match="collide"):
        redact_session(s, UserTeich())


def test_long_slash_runs_without_a_home_path_are_not_scanned():
    s = _session_with("/" * 50_000)
    assert redact_session(s, FakeTeich()).messages[0].text == "/" * 50_000


# --- card numbers, IBANs and undashed SSNs (#66) ---

CARD = "4111 1111 1111 1111"  # a published test number: valid Luhn, fictional
IBAN = "GB82WEST12345698765432"  # a published test IBAN: valid mod 97, fictional


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        (f"Card {CARD} exp", "card"),
        ("pay 4111111111111111.", "card"),
        ("pay 4111-1111-1111-1111!", "card"),
        ("amex 3782 822463 10005.", "card"),
        (f"IBAN {IBAN} ok", "iban"),
        ("iban GB82 WEST 1234 5698 7654 32.", "iban"),
        ("My SSN is 987654320.", "ssn"),
        ("social security number: 987654320", "ssn"),
    ],
)
def test_checksummed_numbers_are_replaced(text, kind):
    out = redact_session(_session_with(text), FakeTeich()).messages[0].text
    assert re.search(rf"redacted_{kind}_1", out)
    assert not re.search(r"\d{4}|GB82", out)


@pytest.mark.parametrize(
    "text",
    [
        "order 1234567890123456 id",  # fails Luhn
        "ts 1700000000123456789 x",  # 19 digits, fails Luhn
        "sha 4111111111111111abc",  # part of a word
        "v1.4111111111111111",  # decimal fraction
        "iban GB82WEST12345698765433",  # fails mod 97
        "id 987654320 and phone 5555550142",  # no SSN trigger word
        "ssn: 987-65-4320 and 12345678901",  # dashed form is teich's, not ours
        "see a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    ],
)
def test_other_numbers_are_unchanged(text):
    out = redact_session(_session_with(text), FakeTeich()).messages[0].text
    assert out == text


def test_same_number_same_placeholder_across_fields_formats_and_sessions():
    fake = FakeTeich()
    s = _session_with(f"a {CARD} b {CARD.replace(' ', '')} c 4012 8888 8888 1881")
    s.title = f"t {CARD}"
    s.messages[0].reasoning = f"r {IBAN} {IBAN[:4]} {IBAN[4:8]}"  # a split IBAN is not an IBAN
    s.metadata = {CARD: [CARD]}
    s.messages[0].tool_calls = [
        ToolCall(id="c1", name="Bash", arguments=json.dumps({"cmd": f"pay {CARD}"})),
        ToolCall(id="c2", name="Bash", arguments=f'{{"cmd": "pay {CARD}'),  # truncated JSON
    ]
    out = redact_session(s, fake)
    assert out.messages[0].text == "a redacted_card_1 b redacted_card_1 c redacted_card_2"
    assert out.title == "t redacted_card_1"
    assert out.messages[0].reasoning.startswith("r redacted_iban_1 ")
    assert out.metadata == {"redacted_card_1": ["redacted_card_1"]}
    assert json.loads(out.messages[0].tool_calls[0].arguments) == {"cmd": "pay redacted_card_1"}
    assert out.messages[0].tool_calls[1].arguments == '{"cmd": "pay redacted_card_1'
    # a second session with the same anonymizer keeps the numbering
    again = redact_session(_session_with(f"x 4012888888881881 y {CARD}"), fake)
    assert again.messages[0].text == "x redacted_card_2 y redacted_card_1"


def test_number_redaction_does_not_mutate_the_input():
    s = _session_with(f"card {CARD}")
    before = s.to_dict()
    redact_session(s, FakeTeich())
    assert s.to_dict() == before


def test_metadata_keys_that_collide_after_number_redaction_raise():
    s = _session_with("x")
    s.metadata = {CARD: "a", CARD.replace(" ", ""): "b"}
    with pytest.raises(ValueError, match="collide"):
        redact_session(s, FakeTeich())


def test_numbering_is_per_anonymizer_even_when_it_is_unhashable():
    class Unhashable(FakeTeich):
        __hash__ = None  # type: ignore[assignment]

    anon, other = Unhashable(), Unhashable()
    first = redact_session(_session_with(f"a {CARD}"), anon).messages[0].text
    second = redact_session(_session_with("b 4012 8888 8888 1881"), anon).messages[0].text
    third = redact_session(_session_with("c 4012 8888 8888 1881"), other).messages[0].text
    assert (first, second, third) == ("a redacted_card_1", "b redacted_card_2", "c redacted_card_1")


def test_real_teich_replaces_cards_ibans_and_undashed_ssn():
    pytest.importorskip("teich.anonymize")
    text = f"card {CARD}, {IBAN}, My SSN is 987654320. and SSN 987-65-4320"
    out = redact_session(_session_with(text)).messages[0].text
    assert "4111" not in out and "GB82" not in out and "987654320" not in out
    assert "987-65-4320" not in out
    assert "redacted_card_1" in out and "redacted_iban_1" in out and "redacted_ssn_1" in out


def test_real_teich_secrets_containing_a_valid_number_are_still_redacted_by_teich():
    pytest.importorskip("teich.anonymize")
    from teich.anonymize import TraceAnonymizer

    for text in (
        "token " + "xox" + "b-2008063608377-3835337406812-AbCdEfGhIjKlMnOpQrStUvWx",
        "password=4111111111111111-hunter2Secret",
        "DB_PASSWORD: 4111111111111111.hunter2Secret",
        "secret=DE89370400440532013000-xyz",
    ):
        guarded = redact_session(_session_with(text), TraceAnonymizer()).messages[0].text
        assert guarded == TraceAnonymizer().anonymize_text(text), text
        for tail in ("hunter2Secret", "AbCdEfGhIjKlMnOpQrStUvWx", "-xyz"):
            assert tail not in guarded
