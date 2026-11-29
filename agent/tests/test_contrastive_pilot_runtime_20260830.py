from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

import pytest

import fortune_agents.supervised_experience as supervised_experience
from fortune_agents.supervised_experience import (
    build_contrastive_anti_pattern_context,
    build_supervised_experience_context,
    load_contrastive_anti_patterns,
)


REQUIRED_PRIVATE_FIELDS = {
    "local_id",
    "round",
    "question_id",
    "wrong_option_label",
    "wrong_option_text",
    "why_plausible",
    "required_evidence",
    "missing_or_conflicting_evidence",
    "why_loses_to_keyed_option",
    "flip_condition",
    "rejection_type",
    "confidence",
    "status",
    "record_kind",
    "epistemic_status",
}

FORBIDDEN_RUNTIME_FIELDS = {
    "round",
    "question_id",
    "question",
    "option",
    "options",
    "answer",
    "answer_letter",
    "birth_data",
    "birth_info",
    "case_details",
}


def _read_jsonl(path: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_jsonl(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n",
        encoding="utf-8",
    )


def _build_synthetic_fixture(root: Path) -> tuple[Path, Path, Path]:
    """Create self-contained synthetic pilot data outside of any real archive."""

    rounds = {1: 2022, 2: 2023, 3: 2024, 4: 2025}
    answer_keys: dict[str, dict] = {}
    private_items: list[dict] = []
    local_id = 0
    question_index = 0

    for round_no in (1, 2, 3, 4):
        round_questions = []
        for _ in range(5):
            question_index += 1
            question_id = f"q_{question_index:03d}"
            options = [
                {"letter": letter, "text": f"合成选项{question_index}{letter}"}
                for letter in ("A", "B", "C", "D")
            ]
            key = {
                "question_id": question_id,
                "round": round_no,
                "question": f"合成题干第{question_index}题：事业应期如何判断",
                "options": options,
                "answer": "A",
            }
            answer_keys[question_id] = key
            round_questions.append(key)

            option_map = {option["letter"]: option["text"] for option in options}
            for wrong_label in ("B", "C", "D"):
                local_id += 1
                private_items.append(
                    {
                        "local_id": f"cp_{local_id:03d}",
                        "round": round_no,
                        "question_id": question_id,
                        "wrong_option_label": wrong_label,
                        "wrong_option_text": option_map[wrong_label],
                        "why_plausible": "该选项混淆了单条神煞与整体格局的结构关系。",
                        "required_evidence": [
                            "需要同时核对命宫、财帛宫与流年四化的结构关系。",
                            "需要区分静态本命信息与动态流年触发信息。",
                        ],
                        "missing_or_conflicting_evidence": {
                            "missing": "缺少对宫位三方四正的整体结构核对。",
                            "conflicting": "单条神煞结论与整体格局存在冲突。",
                        },
                        "why_loses_to_keyed_option": "该选项只依赖局部线索，未通过结构一致性与应期校验。",
                        "flip_condition": "若出现新的、可核验的整体结构证据，则该假设可能反转。",
                        "rejection_type": "structural_inconsistency",
                        "confidence": "medium",
                        "status": "draft",
                        "record_kind": "generated_contrastive_hypothesis",
                        "epistemic_status": "generated_hypothesis",
                    }
                )
        _write_jsonl(
            root / "rounds" / f"round_{round_no}_{rounds[round_no]}" / "answer_key.private.jsonl",
            round_questions,
        )

    runtime_items = []
    for index in range(1, 9):
        runtime_items.append(
            {
                "anti_pattern_id": f"ap_synthetic_{index:03d}",
                "record_kind": "sanitized_anti_pattern_candidate",
                "epistemic_status": "generated_hypothesis",
                "title": f"合成反面模式{index}：过度依赖单一宫位星曜",
                "description": "把单一宫位星曜当作决定性证据，忽略三方四正与流年触发条件的整体校验。",
                "detection_cues": [
                    "只引用一个宫位或一颗星曜就下结论。",
                    "没有区分本命静态结构与流年动态触发。",
                ],
                "correction": "先核对宫位三方四正，再结合流年四化与应期条件做分层判断。",
                "confidence": "medium",
                "status": "draft",
            }
        )

    private_path = root / "private_wrong_option_contrasts.jsonl"
    runtime_path = root / "runtime_anti_pattern_candidates.jsonl"
    _write_jsonl(private_path, private_items)
    _write_jsonl(runtime_path, runtime_items)
    return private_path, runtime_path, root


def _answer_keys(root: Path) -> dict[str, dict]:
    keys: dict[str, dict] = {}
    years = {1: 2022, 2: 2023, 3: 2024, 4: 2025}
    for round_no, year in years.items():
        path = root / "rounds" / f"round_{round_no}_{year}" / "answer_key.private.jsonl"
        for item in _read_jsonl(path):
            keys[item["question_id"]] = item
    return keys


def test_contrastive_pilot_counts_privacy_and_explicit_opt_in_runtime(
    monkeypatch, tmp_path: Path
) -> None:
    private_path, runtime_path, root = _build_synthetic_fixture(tmp_path)
    private = _read_jsonl(private_path)
    runtime = _read_jsonl(runtime_path)
    answer_keys = _answer_keys(root)

    assert len(private) == 60
    assert len({item["local_id"] for item in private}) == 60
    question_ids = {item["question_id"] for item in private}
    assert len(question_ids) == 20

    by_question: dict[str, list[dict]] = defaultdict(list)
    for item in private:
        by_question[item["question_id"]].append(item)
    assert {question_id: len(items) for question_id, items in by_question.items()} == {
        question_id: 3 for question_id in question_ids
    }
    assert Counter(item["round"] for item in private) == {1: 15, 2: 15, 3: 15, 4: 15}
    assert Counter(answer_keys[question_id]["round"] for question_id in question_ids) == {
        1: 5,
        2: 5,
        3: 5,
        4: 5,
    }

    for item in private:
        assert REQUIRED_PRIVATE_FIELDS <= set(item)
        key = answer_keys[item["question_id"]]
        option_map = {option["letter"]: option["text"] for option in key["options"]}
        assert item["wrong_option_label"] != key["answer"]
        assert item["wrong_option_text"] == option_map[item["wrong_option_label"]]
        assert item["record_kind"] == "generated_contrastive_hypothesis"
        assert item["epistemic_status"] == "generated_hypothesis"
        assert item["status"] == "draft"
        assert item["confidence"] in {"low", "medium", "medium_high"}
        assert item["rejection_type"]
        assert isinstance(item["required_evidence"], list) and item["required_evidence"]
        assert set(item["missing_or_conflicting_evidence"]) == {"missing", "conflicting"}
        lowered = json.dumps(item, ensure_ascii=False).lower()
        assert "ground_truth" not in lowered
        assert "official_explanation" not in lowered
        assert "official explanation" not in lowered
        assert "correct_answer" not in item

    assert len(runtime) >= 8
    runtime_blob = json.dumps(runtime, ensure_ascii=False)
    for candidate in runtime:
        assert FORBIDDEN_RUNTIME_FIELDS.isdisjoint(candidate)
        assert candidate["record_kind"] == "sanitized_anti_pattern_candidate"
        assert candidate["epistemic_status"] == "generated_hypothesis"
        assert candidate["status"] == "draft"
    for question_id in question_ids:
        key = answer_keys[question_id]
        assert question_id not in runtime_blob
        assert key["question"] not in runtime_blob
        for option in key["options"]:
            assert option["text"] not in runtime_blob

    monkeypatch.delenv("DESTINY_CONTRASTIVE_ANTI_PATTERNS_ENABLED", raising=False)
    monkeypatch.setenv("DESTINY_CONTRASTIVE_ANTI_PATTERNS_PATH", str(runtime_path))
    monkeypatch.setattr(
        supervised_experience, "_load_core_memory_context", lambda **kwargs: ""
    )
    assert load_contrastive_anti_patterns() == []
    monkeypatch.setenv("DESTINY_CONTRASTIVE_ANTI_PATTERNS_ENABLED", "true")
    loaded = load_contrastive_anti_patterns()
    relevant_question = runtime[0]["title"]
    context, selected = build_contrastive_anti_pattern_context(relevant_question, top_k=4)
    full_context, _ = build_supervised_experience_context(
        relevant_question,
        response_mode="reading",
        top_k=0,
    )
    assert len(loaded) == len(runtime)
    assert 1 <= len(selected) <= 4
    assert "对比性反面经验" in context
    assert context in full_context
    assert build_contrastive_anti_pattern_context("火箭发动机控制器")[1] == []
    assert runtime_blob.find("ftb_") == -1

    monkeypatch.setenv("DESTINY_CONTRASTIVE_ANTI_PATTERNS_ENABLED", "0")
    assert load_contrastive_anti_patterns() == []
    assert build_contrastive_anti_pattern_context("事业应期") == ("", [])
