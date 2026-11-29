from __future__ import annotations

from pathlib import Path
import json
import sys


ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from graph.adapters.subject_router import (
    PRIMARY_SUBJECT_ID,
    is_third_party_chart_request,
    route_subject,
)


POLICY_PATH = ROOT / "graph" / "config" / "graph_config.json"


def _read_policy() -> dict:
    try:
        return json.loads(POLICY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_policy(mode: str) -> None:
    payload = _read_policy()
    if not isinstance(payload, dict):
        payload = {}
    neo4j = payload.setdefault("neo4j", {})
    neo4j["subject_routing_policy"] = {
        "mode": mode,
        "test_subjects_enabled": False,
    }
    POLICY_PATH.parent.mkdir(parents=True, exist_ok=True)
    POLICY_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _assert_route(name: str, condition: bool, payload: dict) -> dict:
    result = {"name": name, "status": "pass" if condition else "fail", "payload": payload}
    if not condition:
        raise AssertionError(json.dumps(result, ensure_ascii=False, indent=2))
    return result


def main() -> None:
    original_exists = POLICY_PATH.exists()
    original_text = POLICY_PATH.read_text(encoding="utf-8") if original_exists else ""
    results: list[dict] = []
    try:
        _write_policy("primary_default")
        customer_route = route_subject("帮客户看盘，出生时间 1992-03-04 08:30，男。")
        friend_route = route_subject("我想看一个朋友的盘，出生时间 1992-03-04 08:30，男。")
        results.append(
            _assert_route(
                "primary_default_customer_routes_primary",
                customer_route.subject_id == PRIMARY_SUBJECT_ID,
                customer_route.to_dict(),
            )
        )
        results.append(
            _assert_route(
                "primary_default_friend_routes_primary",
                friend_route.subject_id == PRIMARY_SUBJECT_ID,
                friend_route.to_dict(),
            )
        )
        results.append(
            _assert_route(
                "primary_default_disables_third_party_chart_intent",
                not is_third_party_chart_request("我想看一个朋友的盘，出生时间 1992-03-04 08:30，男。"),
                {"mode": "primary_default"},
            )
        )

        _write_policy("third_party_guarded")
        guarded_friend_route = route_subject("我想看一个朋友的盘，出生时间 1992-03-04 08:30，男。")
        results.append(
            _assert_route(
                "third_party_guarded_friend_routes_other",
                guarded_friend_route.subject_id.startswith("other:")
                and not guarded_friend_route.is_test
                and guarded_friend_route.requester_subject_id == PRIMARY_SUBJECT_ID
                and guarded_friend_route.test_run_id == "",
                guarded_friend_route.to_dict(),
            )
        )
        results.append(
            _assert_route(
                "third_party_guarded_enables_third_party_chart_intent",
                is_third_party_chart_request("我想看一个朋友的盘，出生时间 1992-03-04 08:30，男。"),
                {"mode": "third_party_guarded"},
            )
        )
        print(json.dumps({"status": "pass", "results": results}, ensure_ascii=False, indent=2))
    finally:
        if original_exists:
            POLICY_PATH.write_text(original_text, encoding="utf-8")
        elif POLICY_PATH.exists():
            POLICY_PATH.unlink()


if __name__ == "__main__":
    main()
