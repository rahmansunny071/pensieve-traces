"""ConvoMem conversations writer tests. Synthetic fixtures only; offline."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from pensieve_traces import Message, RedactionUnavailableError, Session, ToolCall
from pensieve_traces.readers.claude_code import read_project
from pensieve_traces.writers import convomem as convomem_writer
from pensieve_traces.writers.convomem import (
    CONVERSATIONS_FILE,
    MESSAGE_IDS_FILE,
    sessions_to_conversations,
    sessions_to_conversations_with_ids,
    write_conversations,
)

FIX = Path(__file__).parent / "fixtures" / "convomem"


class UpperAnonymizer:
    def __init__(self) -> None:
        self.calls = 0

    def anonymize_text(self, text: str) -> str:
        self.calls += 1
        return text.upper()

    def anonymize_value(self, value):
        if isinstance(value, dict):
            return {k: self.anonymize_value(v) for k, v in value.items()}
        return self.anonymize_text(value) if isinstance(value, str) else value


def sessions() -> list[Session]:
    return read_project(FIX)


# The arena's loaders, reproduced from convomem_arena/data.py (read-only reference).
def parse_conversation(raw: dict) -> dict:
    return {
        "id": str(raw.get("id") or ""),
        "messages": [(m["speaker"], m["text"]) for m in raw["messages"]],
    }


def parse_filler_file(payload: dict) -> list[dict]:
    return [
        parse_conversation(c) for item in payload["evidence_items"] for c in item["conversations"]
    ]


def test_summarize_mode() -> None:
    convs, ids = sessions_to_conversations_with_ids(sessions())
    assert [c["id"] for c in convs] == ["sess-early", "sess-late"]  # ordered by start time
    assert all(c["containsEvidence"] is False for c in convs)
    assert convs[0]["messages"] == [
        {"speaker": "User", "text": "earlier question"},
        {"speaker": "Assistant", "text": "earlier answer"},
    ]
    assert convs[1]["messages"] == [
        {"speaker": "User", "text": "hello there"},
        {"speaker": "Assistant", "text": "Checking the repo.\n[ran Bash: git status]"},
        {"speaker": "Assistant", "text": "[ran Read]"},
        {"speaker": "Assistant", "text": "All clean."},
    ]
    assert ids == {
        "sess-early": ["e1", "e2"],
        "sess-late": ["l1", "l3", "l5", "l7"],
    }


def test_drop_mode() -> None:
    convs, ids = sessions_to_conversations_with_ids(sessions(), tool_activity="drop")
    assert convs[1]["messages"] == [
        {"speaker": "User", "text": "hello there"},
        {"speaker": "Assistant", "text": "Checking the repo."},
        {"speaker": "Assistant", "text": "All clean."},
    ]
    assert ids["sess-late"] == ["l1", "l3", "l7"]


def test_exclusions_and_alignment() -> None:
    for mode in ("summarize", "drop"):
        convs, ids = sessions_to_conversations_with_ids(sessions(), mode)
        blob = json.dumps(convs)
        for hidden in ("meta caveat", "subagent task", "clean tree"):
            assert hidden not in blob
        for c in convs:
            assert len(c["messages"]) == len(ids[c["id"]])
            assert {m["speaker"] for m in c["messages"]} <= {"User", "Assistant"}
        assert len({c["id"] for c in convs}) == len(convs)


def test_sessions_to_conversations_is_sibling_first_element() -> None:
    assert (
        sessions_to_conversations(sessions()) == sessions_to_conversations_with_ids(sessions())[0]
    )


def test_bad_tool_activity() -> None:
    with pytest.raises(ValueError):
        sessions_to_conversations(sessions(), tool_activity="keep")


def test_whitespace_empty_and_no_merge_and_order() -> None:
    t = datetime(2026, 1, 1, tzinfo=UTC)
    undated = Session(
        id="a-undated",
        messages=[Message(id="m1", role="user", text="  \n ")],
    )
    dated = Session(
        id="z-dated",
        started_at=t,
        messages=[
            Message(id="m1", role="assistant", text="one"),
            Message(id="m2", role="assistant", text="two"),
            Message(id="m3", role="system", text="sys"),
        ],
    )
    other = Session(id="b-undated", messages=[Message(id="x", role="user", text="hi")])
    convs, ids = sessions_to_conversations_with_ids([other, undated, dated])
    assert [c["id"] for c in convs] == ["z-dated", "b-undated"]  # undated last, empty omitted
    assert len(convs[0]["messages"]) == 2 and ids["z-dated"] == ["m1", "m2"]


def test_summary_truncated_and_non_object_arguments() -> None:
    msg = Message(
        id="m",
        role="assistant",
        tool_calls=[
            ToolCall("1", "Bash", json.dumps({"command": "echo " + "x" * 200})),
            ToolCall("2", "Bash", "not json"),
            ToolCall("3", "Bash", "[1]"),
        ],
    )
    text = sessions_to_conversations([Session(id="s", messages=[msg])])[0]["messages"][0]["text"]
    first, second, third = text.split("\n")
    assert len(first) <= len("[ran Bash: ]") + 80 and first.endswith("...]")
    assert (second, third) == ("[ran Bash]", "[ran Bash]")


def test_write_default_redacts_with_one_anonymizer(tmp_path: Path) -> None:
    anon = UpperAnonymizer()
    conv_path, ids_path = write_conversations(sessions(), tmp_path, anonymizer=anon)
    assert (conv_path.name, ids_path.name) == (CONVERSATIONS_FILE, MESSAGE_IDS_FILE)
    payload = json.loads(conv_path.read_text())
    loaded = parse_filler_file(payload)
    assert loaded[0]["messages"][0] == ("User", "EARLIER QUESTION")
    # the summary line is built from redacted arguments, so it is redacted too
    assert loaded[1]["messages"][1][1] == "CHECKING THE REPO.\n[ran Bash: GIT STATUS]"
    assert json.loads(ids_path.read_text())["sess-late"] == ["l1", "l3", "l5", "l7"]
    assert anon.calls > 0


def test_write_golden(tmp_path: Path) -> None:
    conv_path, ids_path = write_conversations(sessions(), tmp_path, redact=False)
    assert json.loads(conv_path.read_text()) == json.loads(
        (FIX / "golden.conversations.json").read_text()
    )
    assert json.loads(ids_path.read_text()) == json.loads(
        (FIX / "golden.message_ids.json").read_text()
    )


def test_no_redact_warns(tmp_path: Path) -> None:
    with pytest.warns(UserWarning, match="Redaction disabled"):
        write_conversations(sessions(), tmp_path, redact=False)
    assert "hello there" in (tmp_path / CONVERSATIONS_FILE).read_text()


@pytest.mark.parametrize("existing", [CONVERSATIONS_FILE, MESSAGE_IDS_FILE])
def test_existing_target_refused_nothing_written(tmp_path: Path, existing: str) -> None:
    (tmp_path / existing).write_text("keep me")
    with pytest.raises(FileExistsError):
        write_conversations(sessions(), tmp_path, anonymizer=UpperAnonymizer())
    assert (tmp_path / existing).read_text() == "keep me"
    assert len(list(tmp_path.iterdir())) == 1


def test_second_file_write_failure_leaves_no_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    keep = tmp_path / "notes.txt"
    keep.write_text("keep me")
    real = convomem_writer._write_json
    calls: list[Path] = []

    def flaky(path: Path, data: object) -> None:
        calls.append(path)
        if len(calls) == 2:
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(convomem_writer, "_write_json", flaky)
    with pytest.raises(OSError, match="disk full"):
        write_conversations(sessions(), tmp_path, anonymizer=UpperAnonymizer())
    assert len(calls) == 2
    assert [p.name for p in tmp_path.iterdir()] == ["notes.txt"]
    assert keep.read_text() == "keep me"


def test_target_appearing_before_publish_is_kept_and_other_removed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ids_path = tmp_path / MESSAGE_IDS_FILE
    real = convomem_writer._write_json

    def racing(path: Path, data: object) -> None:
        real(path, data)
        if path.name.startswith(f".{MESSAGE_IDS_FILE}"):
            ids_path.write_text("theirs")  # the user's file shows up mid-run

    monkeypatch.setattr(convomem_writer, "_write_json", racing)
    with pytest.raises(FileExistsError):
        write_conversations(sessions(), tmp_path, anonymizer=UpperAnonymizer())
    assert [p.name for p in tmp_path.iterdir()] == [MESSAGE_IDS_FILE]
    assert ids_path.read_text() == "theirs"


def test_successful_write_leaves_no_part_files(tmp_path: Path) -> None:
    write_conversations(sessions(), tmp_path, anonymizer=UpperAnonymizer())
    assert sorted(p.name for p in tmp_path.iterdir()) == [CONVERSATIONS_FILE, MESSAGE_IDS_FILE]


def test_redaction_unavailable_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "teich", None)
    monkeypatch.setitem(sys.modules, "teich.anonymize", None)
    with pytest.raises(RedactionUnavailableError):
        write_conversations(sessions(), tmp_path)
    assert list(tmp_path.iterdir()) == []


def test_real_teich_redacts_and_ids_unique(tmp_path: Path) -> None:
    pytest.importorskip("teich")
    src = [
        Session(
            id=f"s{i}",
            started_at=datetime(2026, 1, 1 + i, tzinfo=UTC),
            messages=[Message(id="m1", role="user", text="mail jdoe.private@corp-mail.io please")],
        )
        for i in range(2)
    ]
    conv_path, _ = write_conversations(src, tmp_path)
    text = conv_path.read_text()
    assert "jdoe.private@corp-mail.io" not in text
    convs = json.loads(text)["evidence_items"][0]["conversations"]
    assert len({c["id"] for c in convs}) == 2


def _conv_texts(conv: dict) -> list[str]:
    return [m["text"] for m in conv["messages"]]


def test_real_teich_one_placeholder_per_value_across_sessions_and_sources(tmp_path: Path) -> None:
    """One value gets one placeholder in every conversation of a write, whatever its source (#49)."""
    pytest.importorskip("teich.anonymize")
    shared_mail = "sam.lee@vexlor-mail.invalid"
    other_mail = "ana.kim@vexlor-mail.invalid"
    code = Session(
        id="code-1",
        harness="claude-code",
        cwd="/Users/jdoe/app",
        started_at=datetime(2026, 1, 1, tzinfo=UTC),
        messages=[
            Message(id="m1", role="user", text=f"Mail {shared_mail} about /Users/jdoe/app"),
            Message(id="m2", role="assistant", text=f"Also {other_mail}."),
        ],
    )
    chat = Session(
        id="chat-1",
        harness="claude.ai",
        started_at=datetime(2026, 1, 2, tzinfo=UTC),
        messages=[
            Message(id="m1", role="user", text=f"Is it {shared_mail}? I work in /Users/jdoe/app."),
            Message(id="m2", role="assistant", text="Yes, in /home/ana/other."),
        ],
    )
    conv_path, _ = write_conversations([code, chat], tmp_path)
    text = conv_path.read_text()
    for raw in (shared_mail, other_mail, "jdoe"):
        assert raw not in text
    convs = json.loads(text)["evidence_items"][0]["conversations"]
    assert len(convs) == 2
    first, second = (_conv_texts(c) for c in convs)

    def placeholders(texts: list[str], pattern: str) -> list[str]:
        return [p for t in texts for p in re.findall(pattern, t)]

    mail = r"redacted-user\d+@example\.com"
    code_mails = placeholders(first, mail)
    chat_mails = placeholders(second, mail)
    assert len(code_mails) == 2 and len(chat_mails) == 1
    assert chat_mails[0] == code_mails[0]  # the shared email: one placeholder in both sources
    assert code_mails[1] != code_mails[0]  # a different email: a different placeholder
    path = r"/Users/(user\d+)/app"
    assert placeholders(first, path) == placeholders(second, path)
    assert len(placeholders(first, path)) == 1
    assert placeholders(second, r"/home/(user\d+)/other")[0] != placeholders(first, path)[0]


def test_duplicate_session_ids_rejected(tmp_path: Path) -> None:
    a, b = sessions()[0], sessions()[0]
    for call in (
        lambda: sessions_to_conversations_with_ids([a, b]),
        lambda: sessions_to_conversations([a, b]),
        lambda: write_conversations([a, b], tmp_path, redact=False),
    ):
        with pytest.raises(ValueError, match=f"duplicate session id.*{a.id!r}"):
            call()
    assert list(tmp_path.iterdir()) == []


def test_duplicate_id_message_lists_at_most_three() -> None:
    ss = [s for i in range(5) for s in (_named(f"s{i}"), _named(f"s{i}"))]
    with pytest.raises(ValueError, match=r"'s0', 's1', 's2' \(and 2 more\)"):
        sessions_to_conversations_with_ids(ss)


def _named(sid: str) -> Session:
    return Session(
        id=sid, harness="claude_code", messages=[Message(id=f"{sid}-m", role="user", text="hi")]
    )
