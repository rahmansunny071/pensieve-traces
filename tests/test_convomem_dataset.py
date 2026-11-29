"""Dataset layout, no-clobber commit and topics matching. Offline."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from pensieve_traces import Session
from pensieve_traces.builders.convomem import EvidenceItem, EvidenceMessage, dataset
from pensieve_traces.builders.convomem.topics import TopicsError, load_topics, match_topics


def item(category: str, cids: list[str], n: int | None = None) -> EvidenceItem:
    ev = [EvidenceMessage(c, f"{c}-m0", "User", f"text {c}") for c in cids]
    return EvidenceItem(category, n or len(cids), "q?", "a", ev, cids)


CONVS = [
    {"id": c, "containsEvidence": False, "messages": [{"speaker": "User", "text": f"text {c}"}]}
    for c in ("a", "b", "c")
]


def test_layout_folders_and_filler(tmp_path: Path) -> None:
    items = [item("user_facts", ["a"]), item("changing_facts", ["a", "b"])]
    dataset.write_dataset(tmp_path, items, CONVS, {"k": 1})
    base = tmp_path / "core_benchmark/evidence_questions"
    assert (base / "user_evidence/1_evidence/me.json").is_file()
    assert (base / "changing_evidence/2_evidence/me.json").is_file()
    assert sorted(p.name for p in base.iterdir()) == ["changing_evidence", "user_evidence"]
    filler = json.loads((tmp_path / "core_benchmark/filler_conversations/me.json").read_text())
    assert [c["id"] for c in filler["evidence_items"][0]["conversations"]] == ["c"]
    assert json.loads((tmp_path / "build_manifest.json").read_text()) == {"k": 1}


def test_every_item_says_how_it_is_graded(tmp_path: Path) -> None:
    items = [
        item("user_facts", ["a"]),
        item("preferences", ["a"]),
        item("implicit_connections", ["b"]),
        item("changing_facts", ["a", "b"]),
        item("abstention", ["c"]),
        item("assistant_facts", ["c"]),
    ]
    dataset.write_dataset(tmp_path, items, CONVS, {})
    base = tmp_path / "core_benchmark/evidence_questions"
    got = {}
    for path in base.rglob("me.json"):
        for entry in json.loads(path.read_text())["evidence_items"]:
            got[path.parts[-3]] = entry["grading"]
    assert got == {
        "user_evidence": "exact",
        "preference_evidence": "rubric",
        "implicit_connection_evidence": "rubric",
        "changing_evidence": "exact",
        "abstention_evidence": "exact",
        "assistant_facts_evidence": "exact",
    }


def test_an_explicit_grading_is_written_and_a_bad_one_is_refused(tmp_path: Path) -> None:
    ev = [EvidenceMessage("a", "a-m0", "User", "text a")]
    rubric_user_fact = EvidenceItem("user_facts", 1, "q?", "a", ev, ["a"], grading="rubric")
    assert rubric_user_fact.grading == "rubric"
    dataset.write_dataset(tmp_path, [rubric_user_fact], CONVS, {})
    f = tmp_path / "core_benchmark/evidence_questions/user_evidence/1_evidence/me.json"
    assert json.loads(f.read_text())["evidence_items"][0]["grading"] == "rubric"
    with pytest.raises(ValueError):
        EvidenceItem("user_facts", 1, "q?", "a", ev, ["a"], grading="gold")
    with pytest.raises(ValueError):
        EvidenceItem("nonsense", 1, "q?", "a", ev, ["a"])
    changed = item("user_facts", ["a"])
    changed.grading = "gold"  # the writer re-checks: the dataclass is not frozen
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError):
        dataset.write_dataset(other, [changed], CONVS, {})
    assert list(other.iterdir()) == []


def test_persona_names_the_evidence_and_filler_files(tmp_path: Path) -> None:
    dataset.write_dataset(tmp_path, [item("user_facts", ["a"])], CONVS, {"k": 1}, persona="alex")
    dataset.write_dataset(tmp_path, [item("user_facts", ["b"])], CONVS, None, persona="sam-2")
    base = tmp_path / "core_benchmark/evidence_questions/user_evidence/1_evidence"
    assert sorted(p.name for p in base.iterdir()) == ["alex.json", "sam-2.json"]
    fill = tmp_path / "core_benchmark/filler_conversations"
    assert sorted(p.name for p in fill.iterdir()) == ["alex.json", "sam-2.json"]
    assert not (base / "me.json").exists()
    assert json.loads((tmp_path / "build_manifest.json").read_text()) == {"k": 1}
    with pytest.raises(FileExistsError):  # never overwrites
        dataset.write_dataset(tmp_path, [item("user_facts", ["a"])], CONVS, None, persona="alex")


@pytest.mark.parametrize(
    "name", ["", "me.json", "../x", "a/b", ".hidden", "-x", "a b", "me\n", "x" * 65, "é"]
)
def test_a_bad_persona_name_is_refused_before_anything_is_written(
    tmp_path: Path, name: str
) -> None:
    with pytest.raises(ValueError):
        dataset.write_dataset(tmp_path, [item("user_facts", ["a"])], CONVS, {}, persona=name)
    assert list(tmp_path.iterdir()) == []


def test_commit_into_absent_and_existing_out(tmp_path: Path) -> None:
    for name, pre in (("absent", False), ("existing", True)):
        tmp = tmp_path / f"{name}.tmp"
        tmp.mkdir()
        dataset.write_dataset(tmp, [item("user_facts", ["a"])], CONVS, {})
        out = tmp_path / name
        if pre:
            out.mkdir()
        dataset.commit_dataset(tmp, out)
        assert (out / "core_benchmark").is_dir() and (out / "build_manifest.json").is_file()


def test_commit_rolls_back_and_keeps_temp_when_rollback_fails(tmp_path: Path, monkeypatch) -> None:
    tmp, out = tmp_path / "t", tmp_path / "out"
    tmp.mkdir()
    out.mkdir()
    dataset.write_dataset(tmp, [item("user_facts", ["a"])], CONVS, {})
    (tmp / "build_manifest.json").unlink()  # the second step fails
    with pytest.raises(dataset.CommitError) as exc:
        dataset.commit_dataset(tmp, out)  # rollback works: core_benchmark/ is back in tmp
    assert exc.value.kept is None
    assert (tmp / "core_benchmark").is_dir() and not (out / "core_benchmark").exists()
    assert not (out / "build_manifest.json").exists()

    real_rename = os.rename

    def rename(src, dst):
        if Path(dst).parent == tmp:
            raise OSError("no")
        real_rename(src, dst)

    monkeypatch.setattr(dataset.os, "rename", rename)
    with pytest.raises(dataset.CommitError) as exc:
        dataset.commit_dataset(tmp, out)  # rollback fails: temp dir kept, path in the message
    assert exc.value.kept == tmp and str(tmp) in str(exc.value)


def write(tmp_path: Path, data: object) -> Path:
    p = tmp_path / "t.json"
    p.write_text(json.dumps(data))
    return p


def test_topics_matching(tmp_path: Path) -> None:
    topics = load_topics(
        write(tmp_path, {"x": {"ids": ["s1"]}, "y": {"projects": ["DEMO"], "titles": ["Care"]}})
    )
    assert match_topics(topics, Session(id="s1")) == ["x"]
    assert match_topics(topics, Session(id="s2", project="demo")) == ["y"]
    assert match_topics(topics, Session(id="s3", title="Home CARE plan")) == ["y"]
    assert match_topics(topics, Session(id="s4", title="other")) == []


def test_topics_errors_are_named(tmp_path: Path) -> None:
    with pytest.raises(TopicsError, match="topic 'x': unknown key 'bad'"):
        load_topics(write(tmp_path, {"x": {"bad": []}}))
    with pytest.raises(TopicsError, match="topic 'x': no matchers"):
        load_topics(write(tmp_path, {"x": {"ids": []}}))
    with pytest.raises(TopicsError, match="'ids' must be a list of non-empty strings"):
        load_topics(write(tmp_path, {"x": {"ids": [1]}}))
