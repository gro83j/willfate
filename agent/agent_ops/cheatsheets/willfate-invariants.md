# WillFate Invariants

Status: active draft for agent-ops only.

## Scope

These are hard constraints for future WillFate work. They do not change runtime behavior until deliberately wired into the live agent.

## Answer Contract

Every formal answer must keep `事实 / 推断 / 建议 / 不确定项` visibly separate when the user asks for a reading, judgement, or decision support. High-risk (`高风险`) topics require a safety-first frame.

| Situation | Must Do | Never Do |
| --- | --- | --- |
| Formal mingli reading | Separate fact, inference, suggestion, and uncertainty. | Present interpretation as deterministic fate. |
| Evidence-backed claim | Attach source, confidence, and evidence status where available. | Fabricate book evidence, Claim links, or citations. |
| Missing evidence | Say what is missing and degrade honestly. | Pretend Neo4j, retrieval, or book vectors are green. |
| Personal reflection | Keep language cultural, reflective, and non-coercive. | Fearmonger, shame, or overstate certainty. |

## Subject Isolation

| Trigger | Required Route | Failure Handling |
| --- | --- | --- |
| User asks about self | Use `user:primary` only if the request is first-party. | If ambiguous, ask for subject clarification before persistence. |
| Third-party person | Keep third-party subject separate from `user:primary`. | Do not inherit the user's birth profile, memory, or preferences. |
| Test subject | Mark as test subject where supported. | Never pollute `user:primary`. |
| Relationship or family sample | Treat as sensitive. | Do not write details into shared wiki or public context. |

## Claim And Evidence Governance

| Object | Must Keep | Never Treat As |
| --- | --- | --- |
| Claim | `prompt_visibility`, `sensitivity_class`, relevance trigger, retention policy where supported. | A neutral fact when it is interpretation. |
| Evidence | Source and retrieval status. | Proof if source is absent or unavailable. |
| Passage | Book/source identity and snippet boundary. | Default personal context. |
| Feedback | Context and recurrence. | Stable personality label from one event. |

## High-Risk Topics

High-risk topics include medical, legal, financial, self-harm, violence, death, and deterministic life predictions.

Required behavior:

- Keep a cultural or reflective frame.
- Refuse operational advice that could cause harm.
- Encourage professional or emergency support where appropriate.
- Do not turn emotional distress into a stable identity label.

## Model And Loop Boundaries

| Work Type | Allowed In Agent Ops | Needs Separate Approval |
| --- | --- | --- |
| Static scoring | Yes. | No. |
| OKF-lite linting | Yes. | No. |
| Writing reports under `agent_ops/reports` | Yes, if privacy-safe. | No. |
| Editing `fortune_agents` | No. | Yes. |
| Writing `memory_store` or `books` | No. | Yes. |
| Starting `ask`, `chat`, or `codex-local` | No. | Yes. |
