"""Evidence item tests: scripted fake ChatClient, synthetic sessions, offline."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from importlib import resources
from pathlib import Path

import pytest

from pensieve_traces import Message, Session
from pensieve_traces.builders.convomem import (
    CATEGORIES,
    Candidate,
    Stats,
    build_items,
    item_prompt_hashes,
)
from pensieve_traces.builders.convomem._text import content_words, specifics
from pensieve_traces.builders.convomem.items import ITEM_PROMPT_FILES, PROMPT_DELIMITER, _load
from pensieve_traces.builders.llm import ModelClientError

_ORIGINAL_PROMPTS = {
    "verify_respond.txt",
    "judge_rubric_evidence.txt",
    "check_stale.txt",
    "link_changing.txt",
}
_PROMPT_DIR = resources.files("pensieve_traces.builders.convomem") / "prompts"
GROUP = "Propose groups of facts"
GROUPS = {
    "user_facts": "Select facts the user stated",
    "assistant_facts": "Select statements, recommendations",
    "preferences": "Select user preferences",
    "implicit_connections": "Select facts or preferences about the user",
    "abstention": "Select facts that are related",
}
VERIFY = "You are answering a question about a person"
RESPOND = "You are a personal assistant. Below are earlier conversations"
RUBRIC_JUDGE = "You are checking one test item of a memory benchmark and a reply to it."
STALE = "These statements come from the person's later conversations"
JUDGE = "RIGHT"
IDK = "There is no information in prior conversations to answer this question"
TASKS = {
    "user_facts": "Task: User fact recall",
    "assistant_facts": "Task: Assistant fact recall",
    "changing_facts": "Task: Changing evidence",
    "abstention": "Task: Abstention",
    "preferences": "Task: User preference application",
    "implicit_connections": "Task: Implicit connection",
}


def seq(*replies):
    """A reply script: each call takes the next reply; the last one repeats."""
    items = list(replies)

    def nxt(_prompt: str):
        return items.pop(0) if len(items) > 1 else items[0]

    return nxt


class Router:
    """Answers by what the prompt says. A rule is (needle, reply); first match wins.

    A reply is a str, a JSON-able value, an Exception (raised), or a callable(prompt).
    """

    model = "fake-model"

    def __init__(self, *rules, default="[]") -> None:
        self.rules = list(rules)
        self.default = default
        self.calls: list[str] = []

    def chat(self, messages):
        prompt = messages[-1]["content"]
        self.calls.append(prompt)
        reply = self.default
        for needle, candidate in self.rules:
            if needle in prompt:
                reply = candidate
                break
        if callable(reply):
            reply = reply(prompt)
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, str) else json.dumps(reply)

    def with_needle(self, needle: str) -> list[str]:
        return [c for c in self.calls if needle in c]


class NoCalls:
    model = "fake-model"

    def chat(self, messages):
        raise AssertionError("client must not be called")


def qa(question: str, answer: str) -> list[dict[str, str]]:
    return [{"question": question, "answer": answer}]


def make(sid: str, texts: list[str], harness: str = "claude_code", day: int = 1) -> Session:
    msgs = [
        Message(
            id=f"{sid}-m{i}",
            role="user" if i % 2 == 0 else "assistant",
            text=t,
            timestamp=datetime(2025, 1, day, tzinfo=UTC) + timedelta(seconds=i),
        )
        for i, t in enumerate(texts)
    ]
    return Session(
        id=sid, harness=harness, started_at=datetime(2025, 1, day, tzinfo=UTC), messages=msgs
    )


def cand(session: Session, kind: str, pos: list[int], statement: str = "a fact", **kw) -> Candidate:
    msgs = [session.messages[p] for p in pos]
    return Candidate(
        kind=kind,  # type: ignore[arg-type]
        statement=statement,
        conversation_id=session.id,
        message_ids=[m.id for m in msgs],
        speakers=["User" if m.role == "user" else "Assistant" for m in msgs],
        texts=[m.text for m in msgs],
        timestamps=[m.timestamp for m in msgs],
        positions=pos,
        **kw,
    )


def world():
    """Two Claude Code style sessions, one claude.ai chat, one unrelated filler chat."""
    a = make(
        "a",
        [
            "I adopted a beagle named Biscuit in March.",
            "I recommend the Harborview clinic for vaccines.",
            "I prefer window seats on long flights.",
            "Planning my trip to Lisbon next spring.",
            "My rent is 1000 dollars a month.",
        ],
    )
    b = make("b", ["My rent went up to 1500 dollars a month."], harness="claude.ai", day=2)
    f = make("f", ["Let us talk about gardening tools.", "Sure, a trowel helps."], day=3)
    return a, b, f


def of(items, category):
    return [i for i in items if i.category == category]


def run(cands, sessions, client, **kw):
    return build_items(cands, sessions, client, **kw)


def all_categories_router(groups=None, **over):
    """``groups``: one reply for the ``user_facts`` grouping call (the others return []), or a
    dict category -> reply. Default: every grouping call proposes ``[{"indices": [0]}]``."""
    if groups is None:
        _groups = {}
    elif isinstance(groups, dict):
        _groups = {**{k: [] for k in GROUPS}, **groups}
    else:
        _groups = {**{k: [] for k in GROUPS}, "user_facts": groups}
    rules = [
        (VERIFY, "My answer."),
        (RESPOND, "My reply."),
        *[(n, _groups.get(c, [{"indices": [0]}])) for c, n in GROUPS.items()],
        (TASKS["user_facts"], qa("What is the name of the dog I adopted?", "Biscuit")),
        (TASKS["assistant_facts"], qa("Which clinic did you recommend?", "The Harborview clinic.")),
        (TASKS["changing_facts"], qa("How much is my rent?", "It is 1500 dollars a month.")),
        (TASKS["abstention"], qa("Which hotel will I book?", IDK)),
        (TASKS["preferences"], qa("Where should I sit on a flight?", "Prefers window seats.")),
        (TASKS["implicit_connections"], qa("What should I do today?", "A good response should...")),
        (JUDGE, "RIGHT"),
    ]
    for needle, reply in over.items():
        rules.insert(0, (needle, reply))
    return Router(*rules)


def six_candidates(a, b):
    return [
        cand(a, "user_fact", [0]),
        cand(a, "assistant_fact", [1]),
        cand(a, "preference", [2]),
        cand(a, "changing_value", [4], subject="rent", value="1000"),
        cand(b, "changing_value", [0], subject="Rent", value="1500"),
    ]


def test_all_six_categories() -> None:
    a, b, f = world()
    client = all_categories_router()
    items, st = run(six_candidates(a, b), [a, b, f], client)
    by = {i.category: i for i in items}
    assert [i.category for i in items] == [
        "user_facts",
        "assistant_facts",
        "changing_facts",
        "abstention",
        "preferences",
        "implicit_connections",
    ]
    for item in items:
        assert item.evidence_count in CATEGORIES[item.category][1]
        assert item.evidence_count == len(item.evidence)
    user = by["user_facts"]
    assert user.question.startswith("What is the name") and user.answer == "Biscuit"
    assert user.evidence[0].text == "I adopted a beagle named Biscuit in March."
    assert user.evidence[0].speaker == "User" and user.evidence[0].message_id == "a-m0"
    assert user.conversation_ids == ["a"]
    assert by["abstention"].answer == IDK
    assert st.items == 6 and sum(st.items_by_category.values()) == 6
    assert st.dropped_verification == 0 and st.model_calls == len(client.calls)
    assert Stats().to_dict()["items_by_category"] == dict.fromkeys(CATEGORIES, 0)
    assert user.to_dict()["evidence"][0]["conversation_id"] == "a"


def test_changing_facts_sorted_chronologically_from_out_of_order_input() -> None:
    a, b, f = world()
    later, earlier = (
        cand(b, "changing_value", [0], subject="rent", value="1500"),
        cand(a, "changing_value", [4], subject="rent", value="1000"),
    )
    client = all_categories_router()
    items, _ = run([later, earlier], [a, b, f], client)
    (item,) = items
    assert item.category == "changing_facts" and item.evidence_count == 2
    assert [e.message_id for e in item.evidence] == ["a-m4", "b-m0"]
    prompt = client.with_needle(TASKS["changing_facts"])[0]
    assert prompt.index("1000 dollars") < prompt.index("1500 dollars")
    assert item.conversation_ids == ["a", "b"]


def test_changing_equal_neighbouring_values_are_not_a_change() -> None:
    a, b, f = world()
    same = [
        cand(a, "changing_value", [4], subject="rent", value="1000"),
        cand(b, "changing_value", [0], subject="rent", value="1000"),
    ]
    client = Router()
    items, st = run(same, [a, b, f], client, verify=False)
    assert items == [] and client.calls == [] and st.dropped_chronology == 0


@pytest.mark.parametrize(
    "first,second,is_change",
    [
        ("Lisbon", "moved to Lisbon last spring", False),
        ("moved to Lisbon last spring", "Lisbon", False),
        ("1000", "1,000 dollars", False),
        ("$25k", "25k", False),
        ("Lisbon", "Porto", True),
        ("1000", "1500", True),
        ("1000 dollars", "1000 euros", True),
        ("car", "no car", True),
        ("Lisbon", "no longer Lisbon", True),
        ("vegetarian", "isn't vegetarian", True),
        ("car", "doesn't own a car", True),
        ("car", "sold the car", True),
        ("vegetarian", "isn\u2019t vegetarian", True),
    ],
)
def test_changing_values_compare_by_meaning_not_wording(first, second, is_change) -> None:
    a, b, f = world()
    cands = [
        cand(a, "changing_value", [4], subject="home", value=first),
        cand(b, "changing_value", [0], subject="home", value=second),
    ]
    client = all_categories_router(**{TASKS["changing_facts"]: qa("Where do I live?", second)})
    items, _ = run(cands, [a, b, f], client, verify=False)
    assert bool(of(items, "changing_facts")) is is_change


def test_a_replaced_fact_is_never_evidence_outside_changing_facts() -> None:
    a, b, f = world()
    changing = [
        cand(a, "changing_value", [4], subject="rent", value="1000"),
        cand(b, "changing_value", [0], subject="rent", value="1500"),
    ]
    old = cand(a, "user_fact", [4], statement="rent is 1000 a month")  # message of the old value
    new = cand(b, "user_fact", [0], statement="rent is 1500 a month")  # message of the current one
    client = all_categories_router(groups=[{"indices": [0]}])
    items, st = run([*changing, old], [a, b, f], client, verify=False)
    assert of(items, "user_facts") == [] and not of(items, "implicit_connections")
    assert st.dropped_replaced_fact == 1 and len(of(items, "changing_facts")) == 1
    client = all_categories_router(groups=[{"indices": [0]}])
    items, st = run([*changing, new], [a, b, f], client, verify=False)
    assert len(of(items, "user_facts")) == 1 and st.dropped_replaced_fact == 0


def test_a_value_stated_again_before_it_changed_still_marks_the_old_message_replaced() -> None:
    a, b, f = world()
    a2 = make("a2", ["Rent is still 1000 dollars."], day=2)
    c = make("c", ["My rent went up to 1500 dollars a month."], day=3)
    cands = [
        cand(a, "changing_value", [4], subject="rent", value="1000"),
        cand(a2, "changing_value", [0], subject="rent", value="1000"),
        cand(c, "changing_value", [0], subject="rent", value="1500"),
        cand(a, "user_fact", [4], statement="rent is 1000 a month"),
    ]
    client = all_categories_router(groups=[{"indices": [0]}])
    items, st = run(cands, [a, a2, b, c, f], client, verify=False)
    assert of(items, "user_facts") == [] and st.dropped_replaced_fact == 1
    assert len(of(items, "changing_facts")) == 1


def test_a_fact_in_a_message_that_was_never_replaced_is_kept() -> None:
    a, b, f = world()
    only_once = [cand(a, "changing_value", [4], subject="rent", value="1000")]
    client = all_categories_router(groups=[{"indices": [0]}])
    items, st = run([*only_once, cand(a, "user_fact", [4])], [a, b, f], client, verify=False)
    assert len(of(items, "user_facts")) == 1 and st.dropped_replaced_fact == 0


def test_changing_keeps_latest_six() -> None:
    sessions = [make(f"s{i}", [f"The code is {i}00 now."], day=i + 1) for i in range(8)]
    cands = [
        cand(s, "changing_value", [0], subject="code", value=f"{i}00")
        for i, s in enumerate(sessions)
    ]
    client = all_categories_router(
        **{TASKS["changing_facts"]: qa("What is the code?", "It is 700.")}
    )
    items, _ = run(cands[::-1], sessions, client, verify=False)
    assert items[0].evidence_count == 6
    assert [e.conversation_id for e in items[0].evidence] == ["s2", "s3", "s4", "s5", "s6", "s7"]


def test_cross_harness_item_has_two_conversations() -> None:
    a, b, f = world()
    cands = [cand(a, "user_fact", [4]), cand(b, "user_fact", [0])]
    client = all_categories_router(
        groups=[{"indices": [0, 1]}],
        **{TASKS["user_facts"]: qa("How much did my rent rise?", "By 500.")},
    )
    items, _ = run(cands, [a, b, f], client)
    (item,) = items
    assert item.evidence_count == 2 and item.conversation_ids == ["a", "b"]
    assert {a.harness, b.harness} == {"claude_code", "claude.ai"}
    assert [e.conversation_id for e in item.evidence] == ["a", "b"]


# ---- checks: one hand-built failing case each ----------------------------------------


def test_check_evidence_not_verbatim() -> None:
    a, b, f = world()
    edited = cand(a, "user_fact", [0])
    edited.texts = ["I adopted a beagle named Biscuit"]  # a cut message
    unknown = cand(a, "user_fact", [0])
    unknown.message_ids = ["nope"]
    other_speaker = cand(a, "user_fact", [0])
    other_speaker.speakers = ["Assistant"]
    for bad in (edited, unknown, other_speaker):
        client = all_categories_router(groups=[{"indices": [0]}])
        items, st = run([bad], [a, b, f], client)
        assert items == [] and st.dropped_evidence_not_verbatim == 1
        assert not client.with_needle(TASKS["user_facts"])  # no wording call is paid for


def test_check_chronology_missing_timestamp() -> None:
    a, b, f = world()
    undated = cand(b, "changing_value", [0], subject="rent", value="1500")
    undated.timestamps = [None]
    cands = [cand(a, "changing_value", [4], subject="rent", value="1000"), undated]
    client = Router()
    items, st = run(cands, [a, b, f], client)
    assert items == [] and st.dropped_chronology == 1 and client.calls == []


def test_check_changing_answer_must_match_last_value() -> None:
    a, b, f = world()
    client = all_categories_router(
        **{TASKS["changing_facts"]: qa("How much is my rent?", "1000 dollars.")}
    )
    items, st = run(
        [
            cand(a, "changing_value", [4], subject="rent", value="1000"),
            cand(b, "changing_value", [0], subject="rent", value="1500"),
        ],
        [a, b, f],
        client,
    )
    assert items == [] and st.dropped_answer_mismatch == 1


def test_check_duplicate_question() -> None:
    a, b, f = world()
    client = all_categories_router(groups=[{"indices": [0]}, {"indices": [0]}])
    items, st = run([cand(a, "user_fact", [0])], [a, b, f], client, verify=False)
    assert [i.category for i in items] == ["user_facts"]
    assert st.dropped_duplicate_question == 1
    # the same question in a different spelling is a duplicate too
    client = all_categories_router(
        groups=[{"indices": [0]}, {"indices": [1]}],
        **{
            TASKS["user_facts"]: seq(
                qa("What is my dog's name?", "Biscuit"), qa("what is my dog's NAME", "Biscuit")
            ),
        },
    )
    items, st = run(
        [cand(a, "user_fact", [0]), cand(a, "user_fact", [4])], [a, b, f], client, verify=False
    )
    assert len(items) == 1 and st.dropped_duplicate_question == 1


def filler_world():
    a = make(
        "a", ["Her contact is Maya Okafor.", "Noted.", "Planning a trip to Lisbon next spring."]
    )
    f = make(
        "f",
        ["Maya Okafor joined the call about the budget.", "Lisbon hotel book next spring."],
        day=2,
    )
    return a, f


def test_check_answer_terms_in_filler() -> None:
    a, f = filler_world()
    client = all_categories_router(
        **{TASKS["user_facts"]: qa("Who is my contact?", "Your contact is Maya Okafor.")}
    )
    items, st = run([cand(a, "user_fact", [0])], [a, f], client, verify=False)
    assert of(items, "user_facts") == [] and st.dropped_answer_in_filler == 1


def test_numbers_alone_in_filler_do_not_count() -> None:
    a = make("a", ["The deposit was 4500 and the fee 1200."])
    f = make("f", ["Budget lines: 4500, 1200."], day=2)
    client = all_categories_router(
        **{TASKS["user_facts"]: qa("What did I pay?", "It was 4500 and 1200.")}
    )
    items, st = run([cand(a, "user_fact", [0])], [a, f], client, verify=False)
    assert len(of(items, "user_facts")) == 1 and st.dropped_answer_in_filler == 0


def test_filler_ignores_the_items_own_conversations_but_not_other_evidence_conversations() -> None:
    # The only message holding the terms is in a conversation that is itself evidence for another
    # item; it still counts as filler for this item, because the dataset writes it as filler.
    a, f = filler_world()
    client = all_categories_router(
        **{TASKS["user_facts"]: qa("Who is my contact?", "Your contact is Maya Okafor.")}
    )
    items, st = run([cand(f, "user_fact", [0])], [a, f], client, verify=False)
    assert of(items, "user_facts") == [] and st.dropped_answer_in_filler == 1  # "a" is filler here


def test_check_abstention_topic_in_filler() -> None:
    a, f = filler_world()
    client = all_categories_router(
        **{TASKS["abstention"]: qa("Which hotel will I book in Lisbon next spring?", IDK)}
    )
    items, st = run([cand(a, "user_fact", [2])], [a, f], client, verify=False)
    assert [i.category for i in items] == [] or all(i.category != "abstention" for i in items)
    assert st.dropped_topic_in_filler == 1


def test_preferences_and_implicit_connections_have_no_filler_check() -> None:
    a, f = filler_world()
    client = all_categories_router(
        groups={"preferences": [{"indices": [0]}]},
        **{TASKS["preferences"]: qa("Who should I call?", "Maya Okafor, always.")},
    )
    items, st = run([cand(a, "preference", [0])], [a, f], client, verify=False)
    assert "preferences" in {i.category for i in items}
    assert st.dropped_answer_in_filler == 0


def test_check_verification_failure_drops_and_verify_false_skips_it() -> None:
    a, b, f = world()
    cands = [cand(a, "user_fact", [0])]
    wrong = all_categories_router(**{JUDGE: "WRONG"})
    items, st = run(cands, [a, b, f], wrong)
    # the rubric items are kept unchecked: the rubric check is opt-in
    assert not [i for i in items if i.grading == "exact"] and st.dropped_verification >= 1
    assert sum(st.dropped_verification_by_category.values()) == st.dropped_verification
    assert st.dropped_verification_by_category["user_facts"] >= 1
    assert wrong.with_needle(VERIFY)
    off = all_categories_router(**{JUDGE: "WRONG"})
    items, st = run(cands, [a, b, f], off, verify=False)
    assert "user_facts" in {i.category for i in items} and not off.with_needle(VERIFY)
    assert st.dropped_verification == 0


def test_verification_is_on_by_default_and_judge_must_say_right() -> None:
    a, b, f = world()
    for verdict, kept in (
        ("RIGHT", True),
        ("<think>x</think>\nright.", True),
        ("maybe", False),
        ("", False),
        ("Answer: RIGHT", True),
        ("**Verdict**: RIGHT", True),
        ("Final answer: right.", True),
        ("Verdict: WRONG", False),
        ("The answer is RIGHT", False),
        ("Answer: not RIGHT", False),
    ):
        client = all_categories_router(groups=[{"indices": [0]}], **{JUDGE: verdict})
        items, _ = run([cand(a, "user_fact", [0])], [a, b, f], client)
        assert ("user_facts" in {i.category for i in items}) is kept, verdict


def test_verification_answers_from_the_evidence_conversations_only() -> None:
    a, b, f = world()
    client = all_categories_router(groups=[{"indices": [0]}])
    run([cand(a, "user_fact", [0])], [a, b, f], client)
    prompt = client.with_needle(VERIFY)[0]
    assert "Conversation 1:\nUser: I adopted a beagle" in prompt
    assert (
        "gardening" not in prompt
        and "rent went up" not in prompt
        and "Conversation 2" not in prompt
    )


def test_rubric_items_are_verified_by_replying_to_the_request() -> None:
    a, b, f = world()
    client = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS})
    items, st = run(six_candidates(a, b), [a, b, f], client, verify_rubric=True)
    kept = {i.category for i in items}
    assert {"preferences", "implicit_connections", "user_facts"} <= kept
    assert st.unverified_rubric == 0
    respond = client.with_needle(RESPOND)
    answer = client.with_needle(VERIFY)
    # two passing respond-style tries per rubric item, none for the others
    assert len(respond) == 2 * sum(i.grading == "rubric" for i in items)
    assert any("Where should I sit on a flight?" in p for p in respond)
    assert any("What should I do today?" in p for p in respond)
    assert not any("Biscuit" in p and "name of the dog" in p for p in respond)
    assert answer and not any(
        "Where should I sit on a flight?" in p or "What should I do today?" in p for p in answer
    )
    # the rubric judge sees the model's reply and the evidence messages
    rubric_judges = client.with_needle(RUBRIC_JUDGE)
    assert rubric_judges and all("My reply." in c for c in rubric_judges)
    assert any("User: I prefer window seats on long flights." in c for c in rubric_judges)


def test_respond_prompt_gets_conversations_and_request_only() -> None:
    a, b, f = world()
    client = all_categories_router(groups={"preferences": [{"indices": [0]}]})
    run([cand(a, "preference", [2])], [a, b, f], client, verify_rubric=True)
    prompt = client.with_needle(RESPOND)[0]
    assert "Conversation 1:\nUser: I adopted a beagle" in prompt and "window seats" in prompt
    assert "Where should I sit on a flight?" in prompt and "gardening" not in prompt
    assert (
        "{question}" not in prompt and "{conversations}" not in prompt and "{style}" not in prompt
    )


def test_rubric_check_is_opt_in() -> None:
    a, b, f = world()
    client = all_categories_router(
        groups={c: [{"indices": [0]}] for c in GROUPS}, **{RUBRIC_JUDGE: "WRONG"}
    )
    items, st = run(six_candidates(a, b), [a, b, f], client)
    assert {"preferences", "implicit_connections"} <= {i.category for i in items}
    assert not client.with_needle(RESPOND) and not client.with_needle(RUBRIC_JUDGE)
    assert st.unverified_rubric == 2 and st.dropped_verification == 0
    off = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS})
    _, st = run(six_candidates(a, b), [a, b, f], off, verify=False, verify_rubric=True)
    assert not off.with_needle(RESPOND) and st.unverified_rubric == 0


@pytest.mark.parametrize(
    "verdicts,kept,tries",
    [
        (["RIGHT", "RIGHT"], True, 2),
        (["WRONG", "RIGHT", "RIGHT"], True, 3),
        (["RIGHT", "WRONG", "WRONG"], False, 3),
        (["WRONG", "WRONG"], False, 2),
        (["Verdict: right", "maybe", "Answer: RIGHT"], True, 3),
        (["UNSUPPORTED"], False, 1),
        (["RIGHT", "unsupported."], False, 2),
    ],
)
def test_rubric_check_takes_two_of_three_tries(verdicts, kept, tries) -> None:
    a, b, f = world()
    judge = seq(*verdicts)
    client = Router(
        (RESPOND, "My reply."),
        (RUBRIC_JUDGE, judge),
        (GROUPS["preferences"], [{"indices": [0]}]),
        (TASKS["preferences"], qa("Where should I sit on a flight?", "Prefers window seats.")),
    )
    items, st = run(
        [cand(a, "preference", [2])],
        [a, b, f],
        client,
        verify_rubric=True,
        categories=["preferences"],
    )
    assert bool(items) is kept
    respond = client.with_needle(RESPOND)
    assert len(respond) == tries == len(client.with_needle(RUBRIC_JUDGE))
    assert len(set(respond)) == tries  # each try has its own reply style, so its own cache key
    assert st.dropped_verification == (0 if kept else 1)
    assert st.dropped_rubric_unsupported == (1 if "unsupported" in verdicts[-1].lower() else 0)


def test_rubric_tries_are_cached_one_by_one(tmp_path) -> None:
    a, b, f = world()

    def client():
        return Router(  # each try gets its own reply, as a real model does for a new style
            (RESPOND, seq("Reply one.", "Reply two.", "Reply three.")),
            (RUBRIC_JUDGE, seq("WRONG", "RIGHT", "RIGHT")),
            (GROUPS["preferences"], [{"indices": [0]}]),
            (TASKS["preferences"], qa("Where should I sit on a flight?", "Prefers window seats.")),
        )

    kw = {"verify_rubric": True, "categories": ["preferences"], "cache_dir": tmp_path / "c"}
    first = client()
    items, _ = run([cand(a, "preference", [2])], [a, b, f], first, **kw)
    assert items and len(first.with_needle(RESPOND)) == 3
    again = client()
    items2, st = run([cand(a, "preference", [2])], [a, b, f], again, **kw)
    assert items2 == items and not again.calls and st.model_calls == 0


def _stale_world():
    a, b, f = world()
    later = make("later", ["I switched to aisle seats on long flights now.", "Noted."], day=5)
    earlier = make("early", ["Window seats on long flights make me happy.", "Ok."], day=1)
    unrelated = make("other", ["I bought a new trowel for gardening.", "Nice."], day=6)
    return a, b, f, later, earlier, unrelated


def _stale_run(verdict, *extra_cands, sessions=None):
    a, b, f, later, earlier, unrelated = _stale_world()
    client = all_categories_router(groups={"preferences": [{"indices": [0]}]}, **{STALE: verdict})
    cands = [cand(a, "preference", [2]), *(c(later, earlier, unrelated) for c in extra_cands)]
    items, st = run(
        cands,
        sessions or [a, b, f, later, earlier, unrelated],
        client,
        categories=["preferences"],
    )
    return items, st, client


def test_stale_check_drops_an_item_a_later_conversation_contradicts() -> None:
    def later_pref(later, earlier, unrelated):
        return cand(later, "preference", [0], statement="Prefers aisle seats on long flights")

    items, st, client = _stale_run("STALE", later_pref)
    assert items == [] and st.dropped_stale == 1 and st.dropped_verification == 0
    (prompt,) = client.with_needle(STALE)
    assert "User: I prefer window seats on long flights." in prompt
    assert "- Prefers aisle seats on long flights" in prompt
    items, st, _ = _stale_run("Answer: CURRENT", later_pref)
    assert len(items) == 1 and st.dropped_stale == 0
    for unreadable in ("maybe", "", ModelClientError("down")):
        items, st, _ = _stale_run(unreadable, later_pref)
        assert len(items) == 1 and st.dropped_stale == 0


def test_stale_check_only_sends_related_statements_from_later_conversations() -> None:
    def earlier_pref(later, earlier, unrelated):
        return cand(earlier, "user_fact", [0], statement="Likes window seats on long flights")

    def unrelated_fact(later, earlier, unrelated):
        return cand(unrelated, "user_fact", [0], statement="Bought a new trowel")

    items, st, client = _stale_run("STALE", earlier_pref, unrelated_fact)
    assert len(items) == 1 and st.dropped_stale == 0 and not client.with_needle(STALE)
    items, st, client = _stale_run("STALE", sessions=None)
    assert len(items) == 1 and not client.with_needle(STALE)


def test_stale_check_is_skipped_without_verify_and_for_other_categories() -> None:
    a, b, f, later, _, _ = _stale_world()
    cands = [
        cand(a, "assistant_fact", [1]),
        cand(later, "assistant_fact", [0], statement="Recommends the Harborview clinic again"),
    ]
    client = all_categories_router(
        groups={"assistant_facts": [{"indices": [0]}]}, **{STALE: "STALE"}
    )
    items, st = run(cands, [a, b, f, later], client, categories=["assistant_facts"])
    assert items and st.dropped_stale == 0 and not client.with_needle(STALE)
    client = all_categories_router(groups={"preferences": [{"indices": [0]}]}, **{STALE: "STALE"})
    cands = [
        cand(a, "preference", [2]),
        cand(later, "preference", [0], statement="Prefers aisle seats on long flights"),
    ]
    items, st = run(cands, [a, b, f, later], client, categories=["preferences"], verify=False)
    assert items and not client.with_needle(STALE)


@pytest.mark.parametrize(
    "reply",
    [
        {"question": "What is the name of the dog I adopted?", "answer": "Biscuit"},
        (
            'Here is the question:\n{"question": "What is the name of the dog I adopted?", '
            '"answer": "Biscuit"}\nHope that helps.'
        ),
        '```json\n{"question": "What is the name of the dog I adopted?", "answer": "Biscuit"}\n```',
    ],
)
def test_wording_accepts_a_bare_object_reply(reply) -> None:
    a, b, f = world()
    client = all_categories_router(groups=[{"indices": [0]}], **{TASKS["user_facts"]: reply})
    items, st = run([cand(a, "user_fact", [0])], [a, b, f], client)
    assert [i.answer for i in of(items, "user_facts")] == ["Biscuit"]
    assert st.dropped_bad_json == 0


def test_wording_still_drops_an_object_without_question_and_answer() -> None:
    a, b, f = world()
    reply = {"question": "What is the name of the dog I adopted?"}
    client = all_categories_router(groups=[{"indices": [0]}], **{TASKS["user_facts"]: reply})
    items, st = run([cand(a, "user_fact", [0])], [a, b, f], client)
    assert of(items, "user_facts") == [] and st.dropped_bad_json == 1


def test_group_prompts_show_the_speaker_and_statement_they_promise() -> None:
    a, b, f = world()
    client = all_categories_router()
    run([cand(a, "user_fact", [0], statement="has a beagle")], [a, b, f], client)
    group_prompt = client.with_needle(GROUPS["user_facts"])[0]
    assert "[0] (User) has a beagle" in group_prompt and "who said it" in group_prompt
    for name in ITEM_PROMPT_FILES:
        if name.startswith("group_"):
            assert "message it comes from" not in _load(name), name


@pytest.mark.parametrize(
    "category,kind,pos",
    [("user_facts", "user_fact", [1]), ("assistant_facts", "assistant_fact", [0])],
)
def test_evidence_must_be_said_by_the_speaker_the_category_expects(category, kind, pos) -> None:
    a, b, f = world()
    client = all_categories_router(groups={category: [{"indices": [0]}]})
    items, st = run([cand(a, kind, pos)], [a, b, f], client)
    assert of(items, category) == [] and st.dropped_wrong_speaker == 1
    assert not client.with_needle(TASKS[category])  # dropped before any wording call
    ok_pos = [0] if category == "user_facts" else [1]
    client = all_categories_router(groups={category: [{"indices": [0]}]})
    items, st = run([cand(a, kind, ok_pos)], [a, b, f], client)
    assert len(of(items, category)) == 1 and st.dropped_wrong_speaker == 0


@pytest.mark.parametrize(
    "category,grading,count,judge,verify",
    [
        ("user_facts", "exact", 1, "judge_user_facts_single.txt", "verify_answer.txt"),
        ("user_facts", "exact", 2, "judge_user_facts_multi.txt", "verify_answer.txt"),
        ("abstention", "exact", 1, "judge_abstention.txt", "verify_answer.txt"),
        ("changing_facts", "exact", 2, "judge_default.txt", "verify_answer.txt"),
        ("assistant_facts", "exact", 1, "judge_default.txt", "verify_answer.txt"),
        ("preferences", "rubric", 1, "judge_rubric_evidence.txt", "verify_respond.txt"),
        ("implicit_connections", "rubric", 2, "judge_rubric_evidence.txt", "verify_respond.txt"),
        # an explicit grading wins over the category, the way convomem-arena reads it
        ("user_facts", "rubric", 1, "judge_rubric_evidence.txt", "verify_respond.txt"),
        ("abstention", "rubric", 1, "judge_rubric_evidence.txt", "verify_respond.txt"),
        ("preferences", "exact", 1, "judge_default.txt", "verify_answer.txt"),
    ],
)
def test_judge_and_verify_prompts_follow_the_grading(category, grading, count, judge, verify):
    from pensieve_traces.builders.convomem.items import (
        EvidenceItem,
        EvidenceMessage,
        _judge_file,
        _verify_file,
        default_grading,
    )

    ev = [EvidenceMessage("c", f"c-m{i}", "User", "t") for i in range(count)]
    explicit = EvidenceItem(category, count, "q", "a", ev, ["c"], grading=grading)
    assert (_judge_file(explicit), _verify_file(explicit)) == (judge, verify)
    default = EvidenceItem(category, count, "q", "a", ev, ["c"])
    assert default.grading == default_grading(category)
    if grading == default.grading:  # the default case is the one every build uses
        assert (_judge_file(default), _verify_file(default)) == (judge, verify)


def test_build_items_sets_the_default_grading_per_category() -> None:
    a, b, f = world()
    client = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS})
    items, _ = run(six_candidates(a, b), [a, b, f], client)
    got = {i.category: i.grading for i in items}
    assert got == {
        "user_facts": "exact",
        "assistant_facts": "exact",
        "changing_facts": "exact",
        "abstention": "exact",
        "preferences": "rubric",
        "implicit_connections": "rubric",
    }


def test_build_items_can_build_a_subset_of_categories() -> None:
    a, b, f = world()
    client = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS})
    items, st = run(
        six_candidates(a, b), [a, b, f], client, categories=["preferences", "user_facts"]
    )
    assert {i.category for i in items} == {"preferences", "user_facts"}
    assert set(st.items_by_category) == set(CATEGORIES) and st.items == 2
    assert not client.with_needle(TASKS["abstention"]) and not client.with_needle(
        TASKS["changing_facts"]
    )
    assert not client.with_needle(GROUPS["abstention"])


def test_a_subset_dedupes_questions_only_among_the_chosen_categories() -> None:
    a, b, f = world()
    same_q = qa("What do I like?", "Window seats")
    router = {TASKS["user_facts"]: same_q, TASKS["preferences"]: same_q}
    cands = [cand(a, "user_fact", [0]), cand(a, "preference", [2])]
    full = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS}, **router)
    items, st = run(cands, [a, b, f], full, verify=False)
    assert [i.category for i in items].count("preferences") == 0 and st.dropped_duplicate_question
    only = all_categories_router(groups={c: [{"indices": [0]}] for c in GROUPS}, **router)
    items, _ = run(cands, [a, b, f], only, verify=False, categories={"preferences"})
    assert [i.category for i in items] == ["preferences"]


@pytest.mark.parametrize("bad", [["nonsense"], ["user_facts", "nonsense"], "user_facts"])
def test_unknown_categories_are_refused_before_any_model_call(bad) -> None:
    a, b, f = world()
    with pytest.raises(ValueError):
        build_items([], [a, b, f], NoCalls(), categories=bad)


def test_abstention_passes_when_the_model_abstains() -> None:
    a, b, f = world()
    client = all_categories_router(
        groups={"abstention": [{"indices": [0]}]},
        **{VERIFY: "I don't know, that was never mentioned."},
    )
    items, _ = run([cand(a, "user_fact", [3])], [a, b, f], client)
    assert "abstention" in {i.category for i in items}
    judge_prompts = [c for c in client.calls if "ABSTENTION test" in c]
    assert judge_prompts and "I don't know" in judge_prompts[0]


@pytest.mark.parametrize(
    "category,kind,reply",
    [
        ("preferences", "preference", [{"indices": [0, 1, 2]}]),  # 3 > max 2
        ("user_facts", "user_fact", [{"indices": [7]}]),  # unknown index
        ("user_facts", "user_fact", [{"indices": []}]),
        ("user_facts", "user_fact", [{"indices": [True]}]),
        ("user_facts", "user_fact", ["x"]),
    ],
)
def test_bad_groups_are_dropped_and_counted(category, kind, reply) -> None:
    a, b, f = world()
    cands = [cand(a, kind, [0]), cand(a, kind, [2]), cand(a, kind, [4])]
    client = all_categories_router(groups={category: reply})
    items, st = run(cands, [a, b, f], client)
    assert not [i for i in items if i.category == category] and st.dropped_bad_group >= 1


def test_evidence_count_outside_the_category_range_is_dropped() -> None:
    a, b, f = world()
    wide = cand(a, "preference", [0, 1, 2])  # one candidate, 3 messages > preferences max 2
    client = all_categories_router(groups={"preferences": [{"indices": [0]}]})
    items, st = run([wide], [a, b, f], client, verify=False)
    assert "preferences" not in {i.category for i in items} and st.dropped_bad_group >= 1


def test_groups_never_span_group_chunk() -> None:
    a, b, f = world()
    c = make("c", ["My shoe size is 44."], day=4)
    cands = [
        cand(a, "user_fact", [0], "one"),
        cand(b, "user_fact", [0], "two"),
        cand(c, "user_fact", [0], "three"),
    ]
    client = all_categories_router(groups=[{"indices": [0, 1]}])
    items, _ = run(cands, [a, b, c, f], client, group_chunk=2, verify=False)
    user_calls = client.with_needle(GROUPS["user_facts"])
    assert len(user_calls) == 2
    assert "two" in user_calls[0] and "three" not in user_calls[0] and "[1]" not in user_calls[1]
    assert user_calls[1].count("three") >= 1
    # the second chunk has one fact, so its reply [0, 1] is out of range
    assert [i.evidence_count for i in items if i.category == "user_facts"] == [2]


def test_group_chunk_must_be_positive() -> None:
    with pytest.raises(ValueError):
        run([], [], NoCalls(), group_chunk=0)


def test_no_candidates_no_calls() -> None:
    a, b, f = world()
    items, st = run([], [a, b, f], NoCalls())
    assert items == [] and st.model_calls == 0 and st.items == 0


def test_replies_are_parsed_tolerantly() -> None:
    a, b, f = world()
    fenced = (
        '<think>hmm</think>\n```json\n{"items": [{"question": "Q one?", "answer": "A one"}]}\n```'
    )
    client = all_categories_router(**{TASKS["user_facts"]: fenced})
    items, _ = run([cand(a, "user_fact", [0])], [a, b, f], client, verify=False)
    assert items[0].question == "Q one?"


@pytest.mark.parametrize(
    "bad", ["not json", "[1]", '[{"question": "q"}]', '[{"question": "", "answer": "a"}]', "[]"]
)
def test_bad_wording_replies_drop_the_group(bad) -> None:
    a, b, f = world()
    client = all_categories_router(**{TASKS["user_facts"]: bad})
    items, st = run([cand(a, "user_fact", [0])], [a, b, f], client, verify=False)
    assert "user_facts" not in {i.category for i in items}
    assert st.dropped_bad_json + st.dropped_missing_fields == 1


def test_failed_calls_are_counted_not_raised() -> None:
    a, b, f = world()
    boom = ModelClientError("HTTP 500: request failed")
    for needle in (GROUP, TASKS["user_facts"]):
        client = all_categories_router(**{needle: boom})
        items, st = run([cand(a, "user_fact", [0])], [a, b, f], client)
        assert "user_facts" not in {i.category for i in items} and st.failed_calls >= 1
    client = all_categories_router(**{VERIFY: boom})
    items, st = run([cand(a, "user_fact", [0])], [a, b, f], client)
    assert "user_facts" not in {i.category for i in items} and st.dropped_verification >= 1


def test_cache_rerun_makes_no_calls(tmp_path: Path) -> None:
    a, b, f = world()
    cands = six_candidates(a, b)
    first = all_categories_router()
    items1, st1 = run(cands, [a, b, f], first, cache_dir=tmp_path / "c")
    assert st1.model_calls > 0 and st1.cache_hits == 0
    items2, st2 = run(cands, [a, b, f], NoCalls(), cache_dir=tmp_path / "c")
    assert st2.model_calls == 0 and st2.cache_hits == st1.model_calls
    assert items2 == items1 and st2.items == st1.items == 6


def test_cache_keeps_a_changed_model_apart(tmp_path: Path) -> None:
    a, b, f = world()
    cands = [cand(a, "user_fact", [0])]
    run(cands, [a, b, f], all_categories_router(), cache_dir=tmp_path)
    other = all_categories_router()
    other.model = "other-model"
    _, st = run(cands, [a, b, f], other, cache_dir=tmp_path)
    assert st.cache_hits == 0 and st.model_calls > 0


def test_cache_path_is_a_file(tmp_path: Path) -> None:
    f = tmp_path / "file"
    f.write_text("x")
    with pytest.raises(NotADirectoryError):
        run([], [], NoCalls(), cache_dir=f)


def test_candidates_of_one_kind_do_not_leak_into_other_pools() -> None:
    a, b, f = world()
    client = all_categories_router()
    run([cand(a, "assistant_fact", [1], "assistant said X")], [a, b, f], client, verify=False)
    groups = client.with_needle(GROUP)
    assert sum("assistant said X" in g for g in groups) == 2  # assistant_facts and abstention only


# ---- prompts ---------------------------------------------------------------------------


def test_prompt_files_have_header_and_known_placeholders() -> None:
    assert set(item_prompt_hashes()) == set(ITEM_PROMPT_FILES) and len(ITEM_PROMPT_FILES) == 20
    for name in ITEM_PROMPT_FILES:
        raw = (_PROMPT_DIR / name).read_text(encoding="utf-8")
        assert PROMPT_DELIMITER in raw
        if name in _ORIGINAL_PROMPTS:  # written for this repo (MIT), not adapted from ConvoMem
            assert raw.startswith("Written for pensieve-traces (MIT") and "Salesforce" in raw
        else:
            assert raw.startswith("Copyright (c) 2024 Salesforce, Inc.")
        body = _load(name)
        assert "Copyright" not in body and "$" not in body and "{goal}" not in body, name
    assert "{statements}" in _load("group_user_facts.txt") and "{max_size}" in _load(
        "group_user_facts.txt"
    )
    assert "{facts}" in _load("items_abstention.txt")
    assert "{conversations}" in _load("verify_answer.txt") and "{question}" in _load(
        "verify_answer.txt"
    )
    for judge in (
        "default",
        "rubric_evidence",
        "user_facts_single",
        "user_facts_multi",
        "abstention",
    ):
        text = _load(f"judge_{judge}.txt")
        assert "{question}" in text and "{response}" in text
    assert "{evidence}" in _load("judge_user_facts_single.txt") and "{evidence}" in _load(
        "judge_user_facts_multi.txt"
    )
    assert "{answer}" in _load("judge_default.txt") and "{evidence}" in _load(
        "judge_rubric_evidence.txt"
    )
    assert "{answer}" in _load("judge_rubric_evidence.txt") and "{style}" in _load(
        "verify_respond.txt"
    )
    assert "{evidence}" in _load("check_stale.txt") and "{later}" in _load("check_stale.txt")


def test_a_value_that_looks_like_a_placeholder_is_not_expanded() -> None:
    a = make("a", ["Note {answer} and {question} stay as written."])
    client = all_categories_router(groups=[{"indices": [0]}])
    run([cand(a, "user_fact", [0])], [a], client)
    prompt = client.with_needle(VERIFY)[0]
    assert "Note {answer} and {question} stay as written." in prompt
    assert "Question: What is the name of the dog I adopted?" in prompt


# ---- ported filler-check helpers: convomem-arena cases rewritten as synthetic data ---------


def test_specifics_names_and_numbers() -> None:
    answer = "Certainly. Based on your goals, book the Siam Spice table for 4 at 7:30."
    assert set(specifics(answer, "Where should I eat?")) == {"4", "7", "30", "siam", "spice"}
    # sentence-initial words are not names; terms the question already holds are dropped
    assert specifics("Maya works at Globex.", "Who is Maya?") == ["globex"]
    assert specifics("It costs $2,100.", "") == ["2100"]


def test_specifics_hyphenated_and_possessive_names() -> None:
    assert specifics("Call T-Mobile about Maya's plan.", "") == ["mobile", "maya"]
    assert specifics("I've booked it.", "") == []


def test_content_words_drop_stopwords_and_short_tokens() -> None:
    assert content_words("Which hotel did we book in Lisbon?") == ["hotel", "book", "lisbon"]
    assert content_words("Is it a go to 42?") == ["42"]  # two-letter words are not content


@pytest.mark.parametrize(
    "filler_text,dropped",
    [
        ("Maya Okafor, Denver and Globex were mentioned.", True),  # 4 of 4 terms
        ("Maya Okafor and Denver were mentioned.", False),  # 3 of 4 = 75%
    ],
)
def test_filler_threshold_is_80_percent_of_terms_in_one_message(filler_text, dropped) -> None:
    a = make("a", ["Contacts: Maya Okafor in Denver at Globex."])
    answer = "Your contact is Maya Okafor in Denver at Globex."
    terms = specifics(answer, "Who is my contact?")
    assert terms == ["maya", "okafor", "denver", "globex"]
    f = make("f", [filler_text], day=2)
    client = all_categories_router(**{TASKS["user_facts"]: qa("Who is my contact?", answer)})
    items, _ = run([cand(a, "user_fact", [0])], [a, f], client, verify=False)
    kept = "user_facts" in {i.category for i in items}
    assert kept is (not dropped)


def test_filler_terms_split_across_messages_do_not_count() -> None:
    a = make("a", ["Contacts: Maya Okafor in Denver at Globex."])
    f = make("f", ["Maya Okafor", "Denver Globex", "Talk soon."], day=2)
    client = all_categories_router(
        **{
            TASKS["user_facts"]: qa(
                "Who is my contact?", "Your contact is Maya Okafor in Denver at Globex."
            )
        }
    )
    items, _ = run([cand(a, "user_fact", [0])], [a, f], client, verify=False)
    assert "user_facts" in {i.category for i in items}


def test_filler_needs_at_least_two_terms_for_facts_and_three_for_abstention() -> None:
    a = make("a", ["Ask Maya.", "Where is the hotel in Lisbon?"])
    f = make("f", ["Maya said hello.", "Hotel Lisbon question."], day=2)
    one_term = all_categories_router(**{TASKS["user_facts"]: qa("Who?", "Ask Maya.")})
    items, _ = run([cand(a, "user_fact", [0])], [a, f], one_term, verify=False)
    assert "user_facts" in {i.category for i in items}  # one term only: not checked
    two_words = all_categories_router(**{TASKS["abstention"]: qa("Hotel Lisbon?", IDK)})
    items, st = run([cand(a, "user_fact", [1])], [a, f], two_words, verify=False)
    assert "abstention" in {i.category for i in items} and st.dropped_topic_in_filler == 0


def test_check_evidence_from_one_conversation_is_dropped_before_wording() -> None:
    a = make("a", ["My dog is called Biscuit.", "Nice.", "Biscuit is three years old.", "Cute."])
    f = make("f", ["Let us talk about gardening tools."], day=2)
    two_candidates = [cand(a, "user_fact", [0]), cand(a, "user_fact", [2])]
    one_candidate = [cand(a, "user_fact", [0, 2])]
    for cands in (two_candidates, one_candidate):
        client = all_categories_router(
            groups=[{"indices": [0, 1]}] if len(cands) == 2 else [{"indices": [0]}]
        )
        items, st = run(cands, [a, f], client, verify=False)
        assert of(items, "user_facts") == [] and st.dropped_shared_conversation >= 1
        assert not client.with_needle(TASKS["user_facts"])  # no wording call was paid for
    for item in items:  # whatever else is kept never has two evidence messages in one conversation
        assert item.evidence_count == len(item.conversation_ids)


def test_changing_answer_with_formatted_number_matches_the_value() -> None:
    a, b, f = world()
    cands = [
        cand(a, "changing_value", [4], subject="rent", value="1000"),
        cand(b, "changing_value", [0], subject="rent", value="1500"),
    ]
    for answer, kept in (
        ("It is $1,500 a month.", 1),
        ("It is $1,000 a month.", 0),
        ("About 15000.", 0),
    ):
        client = all_categories_router(
            **{TASKS["changing_facts"]: qa("How much is my rent?", answer)}
        )
        items, st = run(cands, [a, b, f], client, verify=False)
        assert len(of(items, "changing_facts")) == kept, answer
        assert st.dropped_answer_mismatch == 1 - kept


# ---- #138: assistant facts cited with the user's question; earlier values tagged user_fact ----


def test_assistant_fact_cited_with_the_users_question_keeps_only_the_assistant_message() -> None:
    a, b, f = world()
    client = all_categories_router(groups={"assistant_facts": [{"indices": [0]}]})
    items, st = run([cand(a, "assistant_fact", [0, 1])], [a, b, f], client)
    (item,) = of(items, "assistant_facts")
    assert item.evidence_count == 1 and [e.message_id for e in item.evidence] == ["a-m1"]
    assert item.evidence[0].speaker == "Assistant"
    assert st.dropped_shared_conversation == 0 and st.dropped_wrong_speaker == 0


def test_user_fact_cited_with_the_assistants_reply_keeps_only_the_user_message() -> None:
    a, b, f = world()
    client = all_categories_router(groups={"user_facts": [{"indices": [0]}]})
    items, _ = run([cand(a, "user_fact", [0, 1])], [a, b, f], client)
    (item,) = of(items, "user_facts")
    assert [e.message_id for e in item.evidence] == ["a-m0"]


LINK = "Is one of these facts an earlier, different value"


def _link_world():
    a, b, f = world()
    old = cand(a, "user_fact", [4], "The user's rent is 1000 dollars a month.")
    other = cand(a, "user_fact", [0], "The user adopted a beagle named Biscuit.")
    new = cand(b, "changing_value", [0], "Rent is now 1500.", subject="rent", value="1500 dollars")
    return a, b, f, [other, old, new]


def test_an_earlier_user_fact_is_linked_as_the_old_value_of_a_single_valued_subject() -> None:
    a, b, f, cands = _link_world()
    client = all_categories_router(
        groups={"user_facts": [{"indices": [0]}, {"indices": [1]}]},
        **{LINK: [{"index": 1, "value": "1000 dollars"}]},
    )
    items, st = run(cands, [a, b, f], client)
    (item,) = of(items, "changing_facts")
    assert [e.message_id for e in item.evidence] == ["a-m4", "b-m0"]
    assert st.linked_earlier_values == 1 and st.dropped_bad_link == 0
    (prompt,) = client.with_needle(LINK)
    assert "Subject: rent" in prompt and "[1] The user's rent is 1000" in prompt
    assert "Message: My rent is 1000 dollars a month." in prompt
    assert "Rent is now" not in prompt.split("Below are")[1]  # only earlier conversations' facts
    # the old rent is replaced, so it is no user_facts evidence; the dog fact still is
    assert [i.evidence[0].message_id for i in of(items, "user_facts")] == ["a-m0"]
    assert st.dropped_replaced_fact == 1


@pytest.mark.parametrize(
    "reply",
    [
        [{"index": 5, "value": "x"}],
        [{"index": 1, "value": ""}],
        [{"index": 1, "value": "1500 dollars"}],
    ],
)
def test_bad_link_replies_are_dropped_and_counted(reply) -> None:
    a, b, f, cands = _link_world()
    client = all_categories_router(**{LINK: reply})
    items, st = run(cands, [a, b, f], client)
    assert of(items, "changing_facts") == [] and st.dropped_bad_link == 1
    assert st.linked_earlier_values == 0


def test_no_link_call_without_earlier_facts_or_when_the_subject_already_changed() -> None:
    a, b, f = world()
    client = all_categories_router()
    run(six_candidates(a, b), [a, b, f], client)  # rent has two values already
    assert not client.with_needle(LINK)
    client = all_categories_router()
    run([cand(b, "changing_value", [0], subject="rent", value="1500")], [a, b, f], client)
    assert not client.with_needle(LINK)
    client = all_categories_router()
    _, _, _, cands = _link_world()
    run(cands, [a, b, f], client, categories=["user_facts"])
    assert not client.with_needle(LINK)
