from __future__ import annotations

import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fortune_agents.llm_agent import LLMAnswerer


SUPERVISED_EXPERIENCE_MARKER = "监督蒸馏经验标识: supervised_experience_v1"
SANITIZED_RETRIEVAL_CONTEXT_MARKER = "脱敏规则检索上下文"

FORBIDDEN_TOKENS = [
    "correct_answer",
    "correct_answer_pointing",
    "question_id",
    "private_rationales",
    "答案",
    "选项",
    "选项A",
    "选项B",
    "选项C",
    "选项D",
    "题干",
    "出生资料",
]


def build_dry_run_reading_prompt() -> str:
    """Build the reading prompt without calling any model provider."""
    return LLMAnswerer._build_prompt(
        question="请正式解盘，重点看事业节奏、婚姻应期与心理校准。",
        references=[],
        ocr_preview="无",
        response_mode="reading",
        style_preferences=["自然、直接、保留不确定项"],
        conversation_history=[
            {"role": "user", "content": "想看事业节奏。"},
            {"role": "assistant", "content": "先区分事实、推断和建议。"},
        ],
        user_context="本次只验证 reading prompt 拼装，不调用任何模型。",
    )


def main() -> int:
    prompt = build_dry_run_reading_prompt()

    required_markers = [
        SUPERVISED_EXPERIENCE_MARKER,
        SANITIZED_RETRIEVAL_CONTEXT_MARKER,
        "当前任务是解盘/排盘分析",
    ]
    missing = [marker for marker in required_markers if marker not in prompt]
    leaked = [token for token in FORBIDDEN_TOKENS if token in prompt]

    if missing or leaked:
        if missing:
            print(f"FAIL missing required markers: {missing}", file=sys.stderr)
        if leaked:
            print(f"FAIL forbidden tokens leaked into prompt: {leaked}", file=sys.stderr)
        return 1

    print("PASS supervised experience dry-run prompt smoke")
    print(f"prompt_chars={len(prompt)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
