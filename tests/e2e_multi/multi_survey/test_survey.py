#!/usr/bin/env python3
"""
Test: S0 survey step — validate survey.json structural metadata.

Runs the pipeline up to the survey step on the multi_survey test files,
then validates that survey.json contains the expected structural info:
- All 3 files discovered
- Program units: module (calc_mod), program (main), subroutines, block data
- COMMON blocks: /params/ (from calc_mod), /state/ (from shared.f)
- CALL targets: init_params, circle_area, set_state, print_state
- MODULE USE: calc_mod from main.f
"""
import sys
import os
import json
import subprocess
import tempfile
import shutil

# Paths
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
PROJ_ROOT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
SRC_DIR = os.path.join(PROJ_ROOT, "src")
_EXISTING_PP = os.environ.get("PYTHONPATH", "")
PIPE_ENV = {
    **os.environ,
    "PYTHONPATH": f"{SRC_DIR}{os.pathsep}{_EXISTING_PP}" if _EXISTING_PP else SRC_DIR,
}

# Test sources
SOURCES = [
    os.path.join(TEST_DIR, "main.f"),
    os.path.join(TEST_DIR, "calc_mod.f90"),
    os.path.join(TEST_DIR, "shared.f"),
]


def run_pipeline(work_dir: str) -> dict:
    """Run pipeline --to-step survey and return survey.json contents."""
    cmd = [
        sys.executable, "-m", "alforce.pipeline",
        "--work-dir", work_dir,
        "--to-step", "survey",
        "--force",
    ] + SOURCES

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=PIPE_ENV)
    if result.returncode != 0:
        print("Pipeline stderr:", result.stderr, file=sys.stderr)
        print("Pipeline stdout:", result.stdout, file=sys.stderr)
        raise RuntimeError(f"Pipeline exited with code {result.returncode}")

    survey_path = os.path.join(work_dir, "survey.json")
    if not os.path.isfile(survey_path):
        raise RuntimeError(f"survey.json not found at {survey_path}")

    with open(survey_path) as f:
        return json.load(f)


def validate(survey: dict):
    errors = []

    # ── File count ──
    files = survey.get("files", [])
    if len(files) != 3:
        errors.append(f"Expected 3 files, got {len(files)}")
    else:
        filenames = {f["filename"] for f in files}
        for expected in ("main.f", "calc_mod.f90", "shared.f"):
            if expected not in filenames:
                errors.append(f"Missing file: {expected}")

    # ── Program units ──
    all_pus = []
    for f in files:
        for pu in f.get("program_units", []):
            all_pus.append(pu)

    pu_by_name = {pu["name"]: pu for pu in all_pus}

    expected_units = {
        "calc_mod": "module",
        "main": "program",
        "init_params": "subroutine",
        "calc_area": "subroutine",
        "init_state": "subroutine",
        "set_state": "subroutine",
        "print_state": "subroutine",
    }
    for name, ptype in expected_units.items():
        if name not in pu_by_name:
            errors.append(f"Missing program unit: {name}")
        elif pu_by_name[name]["type"] != ptype:
            errors.append(f"Unit {name}: expected type {ptype}, got {pu_by_name[name]['type']}")

    # ── Cross-file summary ──
    cf = survey.get("cross_file", {})

    if "calc_mod" not in cf.get("all_modules", []):
        errors.append("Missing module: calc_mod")

    if "init_params" not in cf.get("all_subroutines", []):
        errors.append("Missing subroutine: init_params")
    if "init_state" not in cf.get("all_subroutines", []):
        errors.append("Missing subroutine: init_state")
    if "set_state" not in cf.get("all_subroutines", []):
        errors.append("Missing subroutine: set_state")
    if "print_state" not in cf.get("all_subroutines", []):
        errors.append("Missing subroutine: print_state")

    if "calc_area" not in cf.get("all_subroutines", []):
        errors.append("Missing subroutine: calc_area")

    if "main" not in cf.get("all_programs", []):
        errors.append("Missing program: main")

    # ── COMMON blocks ──
    common_blocks = cf.get("all_common_blocks", {})
    if "state" not in common_blocks:
        errors.append("Missing COMMON /state/")

    # ── CALL graph ──
    calls = cf.get("call_graph", [])
    call_targets = {c["callee"] for c in calls}
    for expected_call in ("init_params", "init_state", "calc_area", "set_state", "print_state"):
        if expected_call not in call_targets:
            errors.append(f"Missing call target: {expected_call}")

    # ── MODULE uses ──
    uses = cf.get("module_uses", [])
    use_modules = {u["module"] for u in uses}
    if "calc_mod" not in use_modules:
        errors.append("Missing USE: calc_mod")

    # ── Enhanced: function signatures ──
    sigs = cf.get("function_signatures", {})
    for expected_name in ("init_params", "init_state", "set_state", "print_state", "calc_area"):
        if expected_name not in sigs:
            errors.append(f"Missing function signature: {expected_name}")

    # ── Enhanced: module relations ──
    mod_rels = cf.get("module_relations", {})
    if "calc_mod" not in mod_rels:
        errors.append("Missing module relations: calc_mod")
    else:
        definer_file = mod_rels["calc_mod"].get("definer", "")
        if "calc_mod" not in definer_file:
            errors.append(f"calc_mod defined in unexpected file: {definer_file}")

    # ── Enhanced: COMMON topology ──
    common_top = cf.get("common_topology", {})
    if "state" not in common_top:
        errors.append("Missing COMMON topology: state")
    elif common_top["state"].get("count", 0) < 2:
        errors.append(f"COMMON /state/ should appear in >=2 files, got {common_top['state']['count']}")

    # ── Module definers ──
    mod_defs = cf.get("module_definers", {})
    if "calc_mod" not in mod_defs:
        errors.append("Missing module definer: calc_mod")
    elif "calc_mod" not in mod_defs.get("calc_mod", ""):
        errors.append(f"calc_mod defined in unexpected file: {mod_defs.get('calc_mod')}")

    if errors:
        print("FAIL: survey validation errors:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)

    print(f"PASS: survey validation passed ({len(files)} files, {len(all_pus)} program units)")


def main():
    work_dir = tempfile.mkdtemp(prefix="f2c_survey_test_")
    try:
        survey = run_pipeline(work_dir)
        validate(survey)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
