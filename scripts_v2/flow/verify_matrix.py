"""Judge the default e2e plus additional same-artifact macro variants.

Each triple is ``label cpp-exe reference-output reference-status``.  The
existing ``verify.py`` remains the sole authority for exit handling and output
comparison; this file only aggregates its verdicts.
"""
from __future__ import annotations

import pathlib
import subprocess
import sys


def main(argv: list[str]) -> int:
    if len(argv) < 6 or (len(argv) - 6) % 4:
        raise SystemExit(
            "usage: verify_matrix.py NAME VERDICT VERIFY.PY CPP REF STATUS "
            "[LABEL CPP REF STATUS]...")
    name, verdict_s, verify_s, *rest = argv
    default = rest[:3]
    variants = rest[3:]
    rows = [("default", default[0], default[1], default[2])]
    rows.extend((variants[i], variants[i + 1], variants[i + 2],
                 variants[i + 3])
                for i in range(0, len(variants), 4))

    verdict = pathlib.Path(verdict_s)
    outcomes: list[tuple[str, str]] = []
    for label, cpp, ref, status in rows:
        row_verdict = verdict.with_name(f".{verdict.name}.{label}.tmp")
        result = subprocess.run(
            [sys.executable, verify_s, name, cpp, ref, str(row_verdict), status],
            check=False)
        if result.returncode != 0 or not row_verdict.is_file():
            row_verdict.unlink(missing_ok=True)
            raise SystemExit(result.returncode or 1)
        outcome = row_verdict.read_text().strip()
        row_verdict.unlink()
        outcomes.append((label, outcome))

    failed = [(label, outcome) for label, outcome in outcomes
              if outcome != "PASS"]
    verdict.parent.mkdir(parents=True, exist_ok=True)
    if not failed:
        verdict.write_text("PASS\n")
        return 0
    # Preserve TIMEOUT as the stem verdict when no comparison produced a
    # semantic mismatch.  A DIFF takes precedence because it is the stronger
    # result when another row also timed out.
    result = "DIFF" if any(v == "DIFF" for _, v in failed) else "TIMEOUT"
    verdict.write_text(result + "\n")
    for label, outcome in failed:
        print(f"{name}[{label}]: {outcome}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
