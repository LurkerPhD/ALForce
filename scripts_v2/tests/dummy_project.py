"""Generate a small synthetic Fortran project for fast EDD-flow testing.

The generated project has:

* a configurable number of Fortran source files, compiled by a real compiler,
* a MODULE/USE dependency graph with no cycles,
* a ``cpp_candidates/`` tree (``.cpp``, ``.h`` and ``parse.json``),
* a private PROTOCOL describing the build,
* a benchmark script, and a fault-injection file.

It is built for real: ``flat_cmake`` turns the protocol into a CMakeLists and
CMake links the units, so a fault has to be a fault the COMPILER sees.  That
is deliberate, and it is what the earlier version of this fixture got wrong.

WHY IT WAS REWRITTEN.  The fixture used to drive a stub builder
(``dummy_build.py``) whose ``_setup_build_dir`` wrote

    #!/bin/sh
    exit 0

as the "executable" and whose ``_build_mixed`` reported a failure by reading
a name out of ``dummy_faults.json``.  Nothing ever compiled or linked, so the
corpus it generated was free to be illegal in three ways at once — every
unit's procedure was named ``dummy`` (multiple definition at link), ``USE``
came after ``IMPLICIT NONE`` (rejected by the compiler), and no unit was a
``PROGRAM`` (no ``main``).  All three were invisible for as long as the stub
stood, and all three surfaced the moment the flow began building from the
protocol.  A fixture whose corpus cannot be built cannot test a flow that
builds.
"""

from __future__ import annotations

import json
from pathlib import Path


def _fortran_source(name: str, module_name: str | None,
                    uses: list[str]) -> str:
    """One unit's Fortran source, legal and uniquely named.

    *name* is the unit's procedure name and must be UNIQUE across the corpus:
    a Fortran procedure name IS its linker symbol, so two units sharing one
    would collide at link with ``multiple definition of `name_'``.

    ``USE`` precedes ``IMPLICIT NONE`` because Fortran requires that order —
    the reverse is rejected ("USE statement cannot follow IMPLICIT NONE"),
    and the bisect flow recompiles a unit as Fortran on a fallback, which is
    where an illegal order shows up.
    """
    if module_name:
        return (
            f"module {module_name}\n"
            "  implicit none\n"
            "  integer :: value = 1\n"
            f"end module {module_name}\n"
        )

    use_lines = "\n".join(f"  use {name}" for name in uses)
    body = f"{use_lines}\n" if use_lines else ""
    return (
        f"subroutine {name}\n"
        f"{body}"
        "  implicit none\n"
        f"  print *, '{name}'\n"
        f"end subroutine {name}\n"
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

    *bad_stems* are unit keys (``Source/f020.f90``) whose conversion output
    does not COMPILE — the only kind of fault a real build can carry.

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

        source_path.write_text(
            _fortran_source(f'u{index:03d}', module_name, uses))

        stem_base = stem[:-4]
        (cpp_dir / "Source").mkdir(parents=True, exist_ok=True)
        # An injected fault is a candidate the COMPILER refuses.  It used to
        # be a name in `dummy_faults.json` that the stub builder read and
        # turned into a fake failure; the build comes from the protocol now,
        # so the fault has to be one the build can actually hit — otherwise
        # the bisect is isolating a stem on the strength of a string.
        injected = f'Source/{stem}' in (bad_stems or [])
        (cpp_dir / "Source" / f"{stem_base}.cpp").write_text(
            "// dummy cpp\n"
            + ("this is not valid C++\n" if injected else "")
        )
        (cpp_dir / "Source" / f"{stem_base}.h").write_text("#pragma once\n")

        files.append({
            "source_path": str(source_path),
            "units": [_parse_unit(stem_base, module_name, uses)],
        })

    # A PROGRAM unit: an executable needs one, and every other unit here is a
    # module or a subroutine.  It is also the unit that makes the link
    # meaningful — without it the "executable" is a library that nobody links
    # and a link error would never be reported.
    main_src = source_dir / "fmain.f90"
    main_src.write_text(
        "program dummy_main\n"
        "  use m000\n"
        "  implicit none\n"
        "  print *, 'dummy'\n"
        "end program dummy_main\n"
    )
    (cpp_dir / "Source" / "fmain.cpp").write_text(
        "// dummy cpp\n"
        "int main() { return 0; }\n")
    (cpp_dir / "Source" / "fmain.h").write_text("#pragma once\n")
    files.append({
        "source_path": str(main_src),
        "units": [{"__type__": "Program", "name": "dummy_main", "body": []}],
    })

    (work_dir / "parse.json").write_text(json.dumps({"files": files}, indent=2))
    (cpp_dir / "_pipeline_done").touch()

    # The corpus's PRIVATE PROTOCOL: the one description the flow reads
    # (scripts_v2.build_plan).  The units to convert and the units the build
    # compiles come from the same artifact, which is what keeps them from
    # disagreeing.  One tree here, so `${TREE}` is its root.
    protocol = {
        "protocol_version": 1,
        "comment": "dummy EDD project",
        "compilation": [
            {
                # The BUILD TREE ROOT, which is what a compile database's
                # `directory` is: the working directory the command ran in.
                # It used to be spelled `${TREE}/Source`, which made the
                # derived root `Source/` and therefore made every source look
                # like it sat AT its tree's root — a corpus shape no real one
                # has, and the one case where the emitter (flat, via
                # `assign_dirs`) and the state keys (root-named, via
                # `final_dirs`) legitimately disagree.  The layout below is
                # the one every real single-tree corpus has (`Source/x.f90`
                # under the tree root is `Source/x.cpp`), so the fixture
                # spells the same shape and all four consumers agree on it.
                "directory": "${TREE}",
                "command": f"gfortran -c {f['source_path']} -o {stem}.o",
                "file": f['source_path'],
                "output": f"{stem}.o",
                "stem": f"Source/{stem}",
                "variant": "fortran",
            }
            for f, stem in zip(files, (Path(f['source_path']).stem
                                       for f in files))
        ],
        "products": [{
            "output": "${TREE}/bin/dummy",
            "kind": "exe",
            "objects": [f"Source/{Path(f['source_path']).stem}"
                        for f in files],
            "driver": "gfortran",
            # The link line is RECORDED, like every other command a protocol
            # carries: the flat generator replays it verbatim rather than
            # re-deriving a link line from the driver's option grammar (see
            # flat_cmake's note).  `@{objects}` stands for the objects of the
            # units SELECTED for this build — the generator expands it from
            # the protocol's own `objects`, so a stem the flow flips to C++
            # contributes its C++ object and the line stays correct.
            "command": "gfortran @{objects} -o ${TREE}/bin/dummy",
            "directory": "${TREE}",
        }],
    }
    (root / "protocol.json").write_text(json.dumps(protocol, indent=2))

    # Recorded for a reader that wants to know what was injected.  It is NOT
    # what makes a build fail — the bad stem's .cpp does not compile — so
    # consulting this file cannot mistake a green build for a faulted one.
    (root / "dummy_faults.json").write_text(
        json.dumps({"bad": bad_stems or []}))

    state = {
        "stem_status": {
            f"Source/{Path(f['source_path']).name}": "TODO"
            for f in files
        },
        "updated": "dummy",
    }
    (root / "f2c_state.json").write_text(json.dumps(state, indent=2))

    # An ALREADY-READY origin: the flow reuses it instead of building, so it
    # has to satisfy the whole contract by itself, executable included.
    origin = root / "origin_release"
    (origin / "dummy").mkdir(parents=True, exist_ok=True)
    (origin / "dummy" / "dummy.out").write_text("golden\n")
    (origin / "bin").mkdir(parents=True, exist_ok=True)
    (origin / "bin" / "dummy").write_text('#!/bin/sh\nexit 0\n')

    runner = root / "dummy_benchmark.py"
    runner.write_text(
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
        # the plan runs it as a SUBPROCESS with its own argv, so the
        # parsing must happen under `__main__` and not at import.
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
        '"""Dummy fixer: repair the stems named in dummy_faults.json."""\n'
        "import json\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        "root = Path(sys.argv[1])\n"
        "faults = root / 'dummy_faults.json'\n"
        "data = json.loads(faults.read_text())\n"
        "stems = sys.argv[2:]\n"
        "data['bad'] = [s for s in data.get('bad', []) if s not in stems]\n"
        "faults.write_text(json.dumps(data))\n"
        # ...and make the conversion output compile again.
        "for s in stems:\n"
        "    sub, name = s.split('/', 1)\n"
        "    cpp = root / 'cpp_candidates' / sub / (Path(name).stem + '.cpp')\n"
        "    if cpp.exists():\n"
        "        cpp.write_text('// dummy cpp\\n')\n"
    )

    # The corpus's ACCEPTANCE, as data — the same shape the real corpora use.
    # The dummy's own verdict is what its script prints, so the plan reads
    # that rather than the harness importing the script for hooks.
    decks = root / "decks"
    decks.mkdir(parents=True, exist_ok=True)
    (decks / "case1.in").write_text("dummy\n")
    (origin / "self_verifying.origin").write_text("reference run was clean\n")
    (root / "verification_plan.json").write_text(json.dumps({
        "plan_version": 1,
        "target": {"kind": "product", "product": "dummy"},
        "cases": {"kind": "one_per_dir", "root": str(decks),
                  "id": {"from": "stem"}, "input": {"name": "{id}.in"}},
        "inputs": {"from": "input_only"},
        "staging": [],
        "run": {"kind": "process",
                "argv": ["python3", str(runner), "-x", "{target}"],
                "cwd": "{work}", "exit_accept": [0], "case_timeout_s": 60},
        "produced": [],
        "golden": {"source": "none", "root": "{origin}", "path": "",
                   "stamp": "self_verifying.origin"},
        "assertions": [{"kind": "self_report", "in": "suite_stdout",
                        "reader": {"pattern": r"PASS: (?P<passed>\d+)"},
                        "require_min": {"passed": 1},
                        "require_zero": ["failed"]}],
        "report": {"repeats": 1},
        "summary": {"require_zero": ["diff", "crash", "timeout"],
                    "require_min": {"pass": 1}},
        "comment": "synthetic corpus",
    }, indent=2))

    cfg = {
        "comment": "dummy EDD benchmark",
        "protocol": "protocol.json",
        "tree_root": str(root),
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
        "protocol": root / "protocol.json",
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
                        help="stems to make fail")
    args = parser.parse_args()
    generate_dummy_project(args.root, n_files=args.files,
                           bad_stems=args.bad)
    print(args.root / "dummy.json")
