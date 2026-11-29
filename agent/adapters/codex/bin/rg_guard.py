from __future__ import annotations

import os
import subprocess
import sys


def _read_max_lines() -> int:
    raw = os.getenv("DESTINY_RG_MAX_LINES", "20000").strip()
    try:
        return max(1, int(raw))
    except ValueError:
        return 20000


def main() -> int:
    real_rg = os.getenv("DESTINY_REAL_RG_BIN", "").strip()
    if not real_rg:
        sys.stderr.write("[destiny-rg-guard] DESTINY_REAL_RG_BIN is not set.\n")
        return 127

    cmd = [real_rg, *sys.argv[1:]]
    max_lines = _read_max_lines()

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
    except OSError as exc:
        sys.stderr.write(f"[destiny-rg-guard] failed to start rg: {exc}\n")
        return 127

    line_count = 0
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line_count += 1
            if line_count > max_lines:
                proc.kill()
                sys.stderr.write(
                    f"[destiny-rg-guard] rg output exceeded {max_lines} lines; aborted to keep the agent responsive.\n"
                )
                return 124
            sys.stdout.write(line)
        return proc.wait()
    except KeyboardInterrupt:
        proc.kill()
        raise


if __name__ == "__main__":
    raise SystemExit(main())
