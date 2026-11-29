"""Main-agent-only old/new comparison runner; synthetic samples, no LLM or writes.

Run from agent: python tests/chart_runtime_compare.py --baseline-root <old npx root>
The old root is only observed here, never a fallback in production.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fortune_agents.chart_runtime import inspect_chart_runtime, resolve_chart_runtime


def evaluate(paths):
    result = subprocess.run(
        ["node", str(Path(__file__).with_suffix(".cjs")), paths["iztro"],
         paths["taibu-core"], "--observe"],
        capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
    )
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, required=True)
    args = parser.parse_args()
    baseline = inspect_chart_runtime(args.baseline_root)
    if baseline["versions"] != {"taibu-mcp": "3.5.0", "taibu-core": "3.5.0", "iztro": "2.5.8"}:
        raise RuntimeError("Baseline must actually resolve taibu 3.5.0 / iztro 2.5.8")
    current = resolve_chart_runtime()
    old = evaluate(baseline["paths"])
    new = evaluate(current.paths)
    regressions = ["explicit_zero", "late_current", "birthday_age", "you_brightness"]
    reproduced = {name: not old["checks"][name] and new["checks"][name] for name in regressions}
    print(json.dumps({"baseline": old, "current": new,
                      "engine_versions": current.engine_versions,
                      "fixed_vs_baseline": reproduced}, ensure_ascii=False, indent=2))
    return 0 if all(new["checks"].values()) and all(reproduced.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
