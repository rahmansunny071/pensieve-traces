"""Structure check for generated ConvoMem datasets. Offline, synthetic data."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from pensieve_traces.builders.convomem import (
    EvidenceItem,
    EvidenceMessage,
    Problem,
    check_dataset,
    dataset,
)
from pensieve_traces.cli import main

EV = "core_benchmark/evidence_questions"
FILLER = "core_benchmark/filler_conversations/me.json"


def conv(cid: str, *texts: str) -> dict:
    return {
        "id": cid,
        "containsEvidence": False,
        "messages": [{"speaker": "User", "text": t} for t in texts],
    }


CONVS = [conv(c, f"fact {c}", f"other {c}") for c in ("a", "b", "c", "d", "e")]


def item(category: str, cids: list[str], n: int | None = None) -> EvidenceItem:
    ev = [EvidenceMessage(c, f"{c}-0", "User", f"fact {c}") for c in cids]
    return EvidenceItem(category, n or len(cids), "q?", "a", ev, cids)


@pytest.fixture
def ds(tmp_path: Path) -> Path:
    items = [
        item("user_facts", ["a"]),
        item("changing_facts", ["b", "c"]),
        item("abstention", ["d"]),
    ]
    dataset.write_dataset(
        tmp_path,
        items,
        CONVS,
        {},
        topics_by_conversation={"a": ["t"], "b": [], "c": [], "d": [], "e": []},
        topic_order=["t"],
    )
    return tmp_path


def edit(path: Path, fn) -> None:
    data = json.loads(path.read_text())
    fn(data)
    path.write_text(json.dumps(data))


def reasons(problems: list[Problem]) -> list[str]:
    return [p.reason for p in problems]


def test_clean_dataset_passes(ds: Path) -> None:
    assert check_dataset(ds) == []


@pytest.mark.parametrize("value", ["rubric", "exact"])
def test_valid_grading_passes(ds: Path, value: str) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0].update(grading=value))
    assert check_dataset(ds) == []


@pytest.mark.parametrize("value", ["Rubric", "", None, 3, ["rubric"], "gold"])
def test_invalid_grading_is_a_problem(ds: Path, value) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0].update(grading=value))
    (p,) = check_dataset(ds)
    assert p.item == 0 and "grading" in p.reason


def test_an_item_without_grading_passes(ds: Path) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0].pop("grading"))
    assert check_dataset(ds) == []


def test_two_personas_in_one_dataset_pass(ds: Path, tmp_path_factory) -> None:
    dataset.write_dataset(
        ds, [item("user_facts", ["e"])], CONVS, None, persona="alex", topics_by_conversation=None
    )
    assert check_dataset(ds) == []
    assert (ds / EV / "user_evidence/1_evidence/alex.json").is_file()
    assert (ds / "core_benchmark/filler_conversations/alex.json").is_file()


def test_missing_evidence_text(ds: Path) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0]["message_evidences"][0].update(text="edited"))
    (p,) = check_dataset(ds)
    assert p.item == 0 and p.file.endswith("user_evidence/1_evidence/me.json")
    assert "not a message" in p.reason


def test_count_outside_range(ds: Path) -> None:
    shutil.copytree(ds / EV / "user_evidence/1_evidence", ds / EV / "user_evidence/9_evidence")
    problems = check_dataset(ds)
    assert len(problems) == 1 and "count 9 not allowed" in problems[0].reason


def test_entries_differ_from_folder_count(ds: Path) -> None:
    f = ds / EV / "changing_evidence/2_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0]["message_evidences"].pop())
    assert any("folder says 2" in r for r in reasons(check_dataset(ds)))


def test_out_of_order_changing_evidence(ds: Path) -> None:
    f = ds / EV / "changing_evidence/2_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0]["message_evidences"].reverse())
    assert reasons(check_dataset(ds)) == ["changing evidence is not in conversation order"]


def test_evidence_from_one_conversation(ds: Path) -> None:
    f = ds / EV / "changing_evidence/2_evidence/me.json"

    def dup(d: dict) -> None:
        d["evidence_items"][0]["message_evidences"][1] = dict(
            d["evidence_items"][0]["message_evidences"][0]
        )

    edit(f, dup)
    assert reasons(check_dataset(ds)) == ["evidence does not come from distinct conversations"]


def test_evidence_conversation_count_mismatch(ds: Path) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0]["conversations"][0].update(containsEvidence=False))
    assert any("marked containsEvidence" in r for r in reasons(check_dataset(ds)))


def test_evidence_conversation_in_filler(ds: Path) -> None:
    edit(ds / FILLER, lambda d: d["evidence_items"][0]["conversations"].append(conv("a", "x")))
    (p,) = check_dataset(ds)
    assert p.file == FILLER and "in the filler file" in p.reason


def test_unknown_category_folder(ds: Path) -> None:
    (ds / EV / "mystery_evidence/1_evidence").mkdir(parents=True)
    (p,) = check_dataset(ds)
    assert p.reason == "unknown category folder" and p.file.endswith("mystery_evidence")


def test_missing_filler_bad_json_and_no_evidence_dir(ds: Path, tmp_path_factory) -> None:
    (ds / FILLER).unlink()
    assert reasons(check_dataset(ds)) == ["filler file missing for evidence file"]
    (ds / EV / "user_evidence/1_evidence/me.json").write_text("{nope")
    assert "not valid JSON" in reasons(check_dataset(ds))
    empty = tmp_path_factory.mktemp("empty")
    assert reasons(check_dataset(empty)) == ["evidence directory not found"]


def test_empty_question_and_wrong_shape(ds: Path) -> None:
    f = ds / EV / "user_evidence/1_evidence/me.json"
    edit(f, lambda d: d["evidence_items"][0].update(question=" "))
    assert reasons(check_dataset(ds)) == ["question missing or empty"]
    f.write_text("[]")
    assert reasons(check_dataset(ds)) == ['no "evidence_items" list']


USER_FILE = "user_evidence/1_evidence/me.json"


def test_conversation_and_message_shape_in_evidence_file(ds: Path) -> None:
    f = ds / EV / USER_FILE

    def drop_messages(d: dict) -> None:
        d["evidence_items"][0]["conversations"].append({"id": "z", "containsEvidence": False})

    edit(f, drop_messages)
    (p,) = check_dataset(ds)
    assert p.item == 0 and p.reason == "conversation 1: messages missing or not a list"

    def drop_speaker(d: dict) -> None:
        d["evidence_items"][0]["conversations"].pop()
        del d["evidence_items"][0]["conversations"][0]["messages"][1]["speaker"]

    edit(f, drop_speaker)
    assert reasons(check_dataset(ds)) == ["conversation 0: message 1 has no speaker"]

    def odd_messages(d: dict) -> None:
        msgs = d["evidence_items"][0]["conversations"][0]["messages"]
        msgs[1] = "text"
        d["evidence_items"][0]["conversations"].append("junk")

    edit(f, odd_messages)
    assert reasons(check_dataset(ds)) == [
        "conversation 0: message 1 is not an object",
        "conversation 1 is not an object",
    ]
    edit(
        f,
        lambda d: d["evidence_items"][0]["conversations"][0]["messages"].__setitem__(
            1, {"speaker": "User", "text": 5}
        ),
    )
    assert reasons(check_dataset(ds)) == [
        "conversation 0: message 1 has no text",
        "conversation 1 is not an object",
    ]


def test_conversation_and_message_shape_in_filler_file(ds: Path) -> None:
    edit(ds / FILLER, lambda d: d["evidence_items"][0]["conversations"][0].pop("messages"))
    (p,) = check_dataset(ds)
    assert p.file == FILLER and p.item == 0
    assert p.reason == "conversation 0: messages missing or not a list"

    def drop_speaker(d: dict) -> None:
        conv0 = d["evidence_items"][0]["conversations"][0]
        conv0["messages"] = [{"text": "x"}]

    edit(ds / FILLER, drop_speaker)
    (p,) = check_dataset(ds)
    assert p.reason == "conversation 0: message 0 has no speaker"
    edit(ds / FILLER, lambda d: d["evidence_items"][0].pop("conversations"))
    assert reasons(check_dataset(ds)) == ["not the filler layout"]


def test_leading_zero_count_folder(ds: Path) -> None:
    src = ds / EV / "user_evidence/1_evidence"
    shutil.copytree(src, ds / EV / "user_evidence/01_evidence")
    (p,) = check_dataset(ds)
    assert p.file.endswith("user_evidence/01_evidence")
    assert p.reason.startswith("leading zero")
    shutil.rmtree(ds / EV / "user_evidence/01_evidence")
    assert check_dataset(ds) == []


def test_deeply_nested_json_is_a_problem(ds: Path, capsys) -> None:
    (ds / EV / USER_FILE).write_text("[" * 100_000)
    (p,) = check_dataset(ds)
    assert p.file.endswith(USER_FILE) and p.reason == "JSON nested too deeply"
    with pytest.raises(SystemExit) as exc:
        main(["check-convomem", str(ds)])
    assert exc.value.code == 1
    out = capsys.readouterr()
    assert "Traceback" not in out.out + out.err
    (ds / FILLER).write_text("[" * 100_000)
    assert "JSON nested too deeply" in reasons(check_dataset(ds))


def test_evidence_speaker_mismatch(ds: Path) -> None:
    f = ds / EV / USER_FILE
    edit(f, lambda d: d["evidence_items"][0]["message_evidences"][0].update(speaker="Assistant"))
    assert reasons(check_dataset(ds)) == ["evidence speaker differs from the conversation's"]
    edit(f, lambda d: d["evidence_items"][0]["message_evidences"][0].update(speaker=" user "))
    assert check_dataset(ds) == []


def snapshot(root: Path) -> dict[str, bytes]:
    return {str(p): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_cli_clean_and_broken(ds: Path, capsys) -> None:
    before = snapshot(ds)
    assert main(["check-convomem", str(ds)]) == 0
    out = capsys.readouterr().out
    assert "user_evidence: 1 files, 1 items" in out and out.rstrip().endswith("ok")
    edit(ds / FILLER, lambda d: d["evidence_items"][0]["conversations"].append(conv("a", "x")))
    after_edit = snapshot(ds)
    with pytest.raises(SystemExit) as exc:
        main(["check-convomem", str(ds)])
    assert exc.value.code == 1
    out = capsys.readouterr().out
    assert f"{FILLER}: 1 evidence conversation(s) in the filler file" in out
    assert "1 problems" in out
    assert snapshot(ds) == after_edit and before != after_edit


def test_cli_missing_dir(tmp_path: Path, capsys) -> None:
    assert main(["check-convomem", str(tmp_path / "nope")]) == 1
    assert "no such directory" in capsys.readouterr().err
