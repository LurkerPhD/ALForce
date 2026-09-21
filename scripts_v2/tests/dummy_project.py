"""Generate a small synthetic Fortran project for fast EDD-flow testing.

The generated project has:

* a configurable number of flat Fortran source files,
* a MODULE/USE dependency graph with no cycles,
* a ``cpp_candidates/`` tree (``.cpp``, ``.h`` and ``parse.json``),
* a dummy builder, benchmark script, and fault-injection file.

The dummy builder fails exactly when the current PASS/WIP set contains one of
the injected ``bad`` stems, so ``find_bad_apples`` can be exercised end-to-end
without compiling real Fortran or running a real agent.
"""

from __future__ import annotations

import json
from pathlib import Path


def _fortran_source(module_name: str | None, uses: list[str]) -> str:
    if module_name:
        return (
            f"module {module_name}\n"
            "  implicit none\n"
            "  integer :: value = 1\n"
            f"end module {module_name}\n"
        )

    use_lines = "\n".join(
        f"  use {name}" for name in uses
    )
    return (
        "subroutine dummy\n"
        "  implicit none\n"
        f"{use_lines}\n"
        "  print *, 'dummy'\n"
        "end subroutine dummy\n"
    )


def _parse_unit(stem: str, module_name: str | None, uses: list[str]) -> dict:
    if module_name:
        return {"__type__": "Module", "name": module_name, "body": []}
    return {
        "__type__": "Subroutine",
        "name": stem,
        "body": [
            {"__type__": "UseStmt", "module_name": name}
            for name in uses
        ],
    }


def generate_dummy_project(
    root: Path,
    *,
    n_files: int = 200,
    bad_stems: list[str] | None = None,
) -> dict:
    """Generate a dummy EDD project under *root*.

    Returns a dict with the generated config and paths.
    """
    root.mkdir(parents=True, exist_ok=True)
    source_dir = root / "Source"
    cpp_dir = root / "cpp_candidates"
    work_dir = cpp_dir / ".f2c_work"
    source_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True)

    n_producers = max(2, n_files // 8)
    files = []

    for index in range(n_files):
        stem = f"f{index:03d}.f90"
        source_path = source_dir / stem
        module_name = None
        uses: list[str] = []

        if index < n_producers:
            module_name = f"m{index:03d}"
        else:
            uses.append(f"m{(index - n_producers) % n_producers:03d}")

        source_path.write_text(_fortran_source(module_name, uses))

        subdir = "Source"
        stem_base = stem[:-4]
        (cpp_dir / subdir).mkdir(parents=True, exist_ok=True)
        (cpp_dir / subdir / f"{stem_base}.cpp").write_text(
            "// dummy cpp\n"
        )
        (cpp_dir / subdir / f"{stem_base}.h").write_text(
            "#pragma once\n"
        )

        files.append({
            "source_path": str(source_path),
            "units": [_parse_unit(stem_base, module_name, uses)],
        })

    (work_dir / "parse.json").write_text(json.dumps({"files": files}, indent=2))
    (cpp_dir / "_pipeline_done").touch()

    state = {
        "stem_status": {
            f"Source/{Path(f['source_path']).name}": "TODO"
            for f in files
        },
        "updated": "dummy",
    }
    (root / "f2c_state.json").write_text(json.dumps(state, indent=2))

    bad = bad_stems or []
    (root / "dummy_faults.json").write_text(json.dumps({"bad": bad}))

    # An already-ready origin skips real benchmark generation — so it has to
    # satisfy the whole contract by itself, INCLUDING the executable.  It did
    # not used to: the fixture wrote its golden into `origin_release/` while
    # the flow looked in `origin_<mode>/`, the two never matched, and the
    # build ran anyway.  Now they are one directory (which is the point of
    # the unified origin), the skip takes effect, and a golden without an
    # executable is a corpus the benchmark cannot run.
    origin = root / "origin_release"
    (origin / "dummy").mkdir(parents=True, exist_ok=True)
    (origin / "dummy" / "dummy.out").write_text("golden\n")
    (origin / "bin").mkdir(parents=True, exist_ok=True)
    (origin / "bin" / "dummy").write_text('#!/bin/sh\nexit 0\n')

    build_script = root / "dummy_build.py"
    build_script.write_text(
        '"""Dummy builder for synthetic EDD tests."""\n'
        "import json\n"
        "from pathlib import Path\n\n"
        "BINARY_NAME = 'dummy'\n\n\n"
        "def _get_flags(mode):\n"
        "    return [], []\n\n\n"
        "def _setup_build_dir(build_dir, cpp_candidates_dir=None):\n"
        "    bin_dir = build_dir / 'bin'\n"
        "    bin_dir.mkdir(parents=True, exist_ok=True)\n"
        "    (bin_dir / BINARY_NAME).write_text('#!/bin/sh\\nexit 0\\n')\n\n\n"
        "def _build_fort(build_dir, jobs, fflags, clean=False):\n"
        "    _setup_build_dir(build_dir)\n"
        "    return True, 'dummy fortran build ok'\n\n\n"
        "def _regenerate_makefiles(build_dir, converted, fflags, cxxflags):\n"
        "    return None\n\n\n"
        "def _stem_compiled_as_cpp(build_dir, stem, cpp_candidates=None):\n"
        "    # The same rule _build_mixed uses: a stem compiles as C++ while\n"
        "    # its candidate .cpp is present.\n"
        "    base = cpp_candidates if cpp_candidates is not None \\\n"
        "        else build_dir.parent / 'cpp_candidates'\n"
        "    sub, fname = stem.split('/', 1)\n"
        "    s = Path(fname).stem\n"
        "    return ((base / sub / f'{s}.cpp').exists()\n"
        "            or (base / f'{s}.cpp').exists())\n\n\n"
        "def _build_mixed(build_dir, f2c_state, jobs, fflags, cxxflags,\n"
        "                 clean=False, incremental=False,\n"
        "                 cpp_candidates_dir=None, prev_converted=None):\n"
        "    _setup_build_dir(build_dir)\n"
        "    target_dir = build_dir.parent\n"
        "    faults_path = target_dir / 'dummy_faults.json'\n"
        "    faults = set(json.loads(faults_path.read_text()).get('bad', []))\n"
        "    stem_status = f2c_state.get('stem_status', {})\n"
        "    active = {s for s, st in stem_status.items()\n"
        "              if st in ('PASS', 'WIP')}\n"
        "    # Mirror the real build contract: PASS+WIP stems compile from\n"
        "    # .cpp only while a candidate .cpp exists.  A stem whose .cpp\n"
        "    # was retired (bisect fallback to Fortran) builds from .f and\n"
        "    # cannot trigger an injected C++ fault.\n"
        "    cpp_dir = target_dir / 'cpp_candidates'\n"
        "    def _has_cpp(key):\n"
        "        sub, fname = key.split('/', 1)\n"
        "        stem = Path(fname).stem\n"
        "        return ((cpp_dir / sub / f'{stem}.cpp').exists()\n"
        "                or (cpp_dir / f'{stem}.cpp').exists())\n"
        "    bad = sorted((active & faults) - {s for s in active\n"
        "                                       if not _has_cpp(s)})\n"
        "    if bad:\n"
        "        return False, 'BUILD_FAIL: ' + ' '.join(bad)\n"
        "    return True, 'dummy mixed build ok'\n"
    )

    benchmark_script = root / "dummy_benchmark.py"
    benchmark_script.write_text(
        "#!/usr/bin/env python3\n"
        "import argparse\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('-x')\n"
        "p.add_argument('--baseline')\n"
        "p.add_argument('--timeout')\n"
        "p.add_argument('-k', action='store_true')\n\n\n"
        # A GUARD, and not decoration: the harness IMPORTS this file to read
        # the corpus's hooks (see edd.bench_hooks.corpus_module), so
        # module-level argument parsing runs at import time and kills the
        # process it was imported into.  Every shipped benchmark script
        # already has one; the fixture did not, which is why it was the only
        # place this showed up.
        "def main():\n"
        "    args, _ = p.parse_known_args()\n"
        "    if not args.x or not Path(args.x).exists():\n"
        "        print('BENCH_ERROR: missing executable')\n"
        "        return 1\n"
        "    print('PASS: 1')\n"
        "    return 0\n\n\n"
        "if __name__ == '__main__':\n"
        "    sys.exit(main())\n"
    )

    fix_script = root / "dummy_fix.py"
    fix_script.write_text(
        "#!/usr/bin/env python3\n"
        "import argparse\n"
        "import json\n"
        "from pathlib import Path\n\n"
        "p = argparse.ArgumentParser()\n"
        "p.add_argument('root')\n"
        "p.add_argument('stem')\n"
        "args = p.parse_args()\n"
        "path = Path(args.root) / 'dummy_faults.json'\n"
        "data = json.loads(path.read_text())\n"
        "data['bad'] = [s for s in data.get('bad', []) if s != args.stem]\n"
        "path.write_text(json.dumps(data))\n"
    )

    cfg = {
        "comment": "dummy EDD benchmark",
        "build_script": "dummy_build.py",
        "benchmark_script": "dummy_benchmark.py",
        "source_dirs": ["Source"],
        "target_dir": str(root),
        "module_dirs": ["mod"],
        "fc": "gfortran",
        "jobs": 1,
    }
    (root / "dummy.json").write_text(json.dumps(cfg, indent=2))

    return {
        "config": root / "dummy.json",
        "source_dir": source_dir,
        "cpp_dir": cpp_dir,
        "build_script": build_script,
        "benchmark_script": benchmark_script,
        "fix_script": fix_script,
        "faults": root / "dummy_faults.json",
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Generate a synthetic EDD benchmark project")
    parser.add_argument("root", type=Path, help="project root")
    parser.add_argument("--files", type=int, default=200,
                        help="number of Fortran files (default 200)")
    parser.add_argument("--bad", nargs="*", default=[],
                        help="injected bad stem keys")
    args = parser.parse_args()
    generate_dummy_project(args.root, n_files=args.files,
                           bad_stems=args.bad)
    print(args.root / "dummy.json")
