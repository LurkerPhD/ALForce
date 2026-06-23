#!/usr/bin/env python3
"""
NASTRAN-95 Loop — Iterate over all converted .cpp files and debug each one.

For each successfully-converted file (from f2c_temp/{mis,mds,bd}/), calls
`copilot -p` to invoke the `nastran-debug` skill.  The skill builds the C++
binary with that one file, runs the verification benchmark, diagnoses the
first FAIL, and either fixes it or creates a minimal gap test.

Results are accumulated into a global summary (loop_state.json).

Usage:
    pypy3 loop_nastran.py                          # Debug all converted files
    pypy3 loop_nastran.py --resume                 # Skip already-tested files
    pypy3 loop_nastran.py --target mis/a42a8       # Single target (debug)
"""

import sys
import subprocess
import argparse
import json
import time
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
BUILD_DIR = PROJECT_ROOT / 'build_nastran' / 'nastran_cpp'
F2C_TEMP = BUILD_DIR / 'f2c_temp'
SUMMARY_DIR = BUILD_DIR / 'f2c_log'
LOOP_STATE_FILE = BUILD_DIR / 'loop_state.json'

# copilot environment (matches loop.py)
COPILOT_ENV = {
    "COPILOT_PROVIDER_TYPE": "anthropic",
    "COPILOT_PROVIDER_BASE_URL": "https://api.deepseek.com/anthropic",
    "COPILOT_PROVIDER_API_KEY": "sk-3616ac9fb60c4d05b01a87f164cd43be",
    "COPILOT_MODEL": "deepseek-v4-flash",
    "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "840000",
    "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "128000",
    "COPILOT_OFFLINE": "true",
}


def scan_targets() -> list[tuple[str, str]]:
    """Return list of (subdir, stem) from f2c_temp/{mis,mds,bd}/.cpp files."""
    targets: list[tuple[str, str]] = []
    for sub in ('mis', 'mds', 'bd'):
        d = F2C_TEMP / sub
        if not d.exists():
            continue
        for cpp in sorted(d.glob('*.cpp')):
            targets.append((sub, cpp.stem))
    return targets


def load_state() -> dict:
    if LOOP_STATE_FILE.exists():
        return json.loads(LOOP_STATE_FILE.read_text())
    return {'tested': [], 'results': []}


def save_state(state: dict) -> None:
    LOOP_STATE_FILE.write_text(json.dumps(state, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(
        description='NASTRAN-95 Loop — debug each converted file via nastran-debug skill')
    parser.add_argument('--resume', '-r', action='store_true',
                        help='Skip files already tested (from loop_state.json)')
    parser.add_argument('--target', '-t', action='append', default=[],
                        help='Run only specific target(s) like mis/a42a8')
    parser.add_argument('--dry-run', '-n', action='store_true',
                        help='Print what would be done without doing it')
    args = parser.parse_args()

    targets = scan_targets()
    print(f"Scanned {len(targets)} converted files from f2c_temp/")

    # Filter by --target if given
    if args.target:
        parsed_targets: list[tuple[str, str]] = []
        for t in args.target:
            # If it's a JSON file in {f: [...]} format, load targets from it
            t_path = Path(t)
            if t_path.exists() and t_path.suffix in ('.json',):
                try:
                    data = json.loads(t_path.read_text())
                    for item in data.get('f', []):
                        # item is like "mis/adri.f" → strip .f
                        item = item.replace('.f', '', 1)
                        if '/' in item:
                            sub, stem = item.split('/', 1)
                            parsed_targets.append((sub, stem))
                        else:
                            for s, st in targets:
                                if st == item:
                                    parsed_targets.append((s, st))
                except (json.JSONDecodeError, KeyError) as e:
                    print(f"Error parsing JSON file {t}: {e}", file=sys.stderr)
                    sys.exit(1)
            elif '/' in t:
                sub, stem = t.split('/', 1)
                parsed_targets.append((sub, stem))
            else:
                for s, st in targets:
                    if st == t:
                        parsed_targets.append((s, st))
        targets = parsed_targets
        print(f"  --target filter: {len(targets)} files selected")

    if not targets:
        print("No targets to process.")
        return

    if args.dry_run:
        print(f"Would debug {len(targets)} targets:")
        for subdir, stem in targets[:20]:
            print(f"  copilot -p \"nastran debug for target {subdir}/{stem}\"")
        if len(targets) > 20:
            print(f"  ... and {len(targets) - 20} more")
        return

    state = load_state()
    tested_set = set(state.get('tested', []))
    results = state.get('results', [])

    n_pass = 0
    n_fail = 0
    n_skip = 0

    for i, (subdir, stem) in enumerate(targets):
        key = f"{subdir}/{stem}"

        # Check previously tested
        if args.resume and key in tested_set:
            n_skip += 1
            continue

        print()
        print("=" * 60)
        print(f"  [{i+1}/{len(targets)}] Debugging {key}")
        print("=" * 60)

        # Invoke nastran-debug skill via copilot -p
        prompt_json = json.loads((PROJECT_ROOT / 'prompt.json').read_text())
        prompt = '\n'.join(prompt_json['nastran']).format(key=key)
        env = {**os.environ, **COPILOT_ENV}
        cmd = ["copilot", "--allow-all-tools", "--resume", "-p", prompt]
        print(f"  Running: {' '.join(cmd)}")
        proc = subprocess.run(
            cmd,
            env=env,
            cwd=PROJECT_ROOT)

        # Determine result from exit code
        result = 'PASS' if proc.returncode == 0 else 'FAIL'
        ts = time.strftime('%Y-%m-%d %H:%M:%S')

        tested_set.add(key)
        results.append({
            'target': key,
            'result': result,
            'timestamp': ts,
        })
        save_state({'tested': sorted(tested_set), 'results': results})

        if result == 'PASS':
            n_pass += 1
        else:
            n_fail += 1

        print(f"  Result: {result}")
        print()

    # ── Final summary ──
    print()
    print("=" * 60)
    print("  LOOP COMPLETE")
    print("=" * 60)
    print(f"  Total targets:    {len(targets)}")
    print(f"  PASS:             {n_pass}")
    print(f"  FAIL:             {n_fail}")
    print(f"  Skipped (resume): {n_skip}")
    print(f"  State file:       {LOOP_STATE_FILE}")

    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    summary_path = SUMMARY_DIR / '_loop_summary.txt'
    lines: list[str] = [
        f"# NASTRAN loop summary",
        f"# Time: {time.strftime('%Y-%m-%d %H:%M:%S')}",
        f"# Total targets: {len(targets)}",
        "",
        f"=== PASS ({n_pass}) ===",
    ]
    for r in results:
        if r['result'] == 'PASS':
            lines.append(f"  {r['target']}  {r['timestamp']}")
    lines.append("")
    lines.append(f"=== FAIL ({n_fail}) ===")
    for r in results:
        if r['result'] != 'PASS':
            lines.append(f"  {r['target']}  {r['timestamp']}")
    lines.append("")
    summary_path.write_text('\n'.join(lines) + '\n')
    print(f"  Loop summary:     {summary_path}")
    print()


if __name__ == '__main__':
    main()
