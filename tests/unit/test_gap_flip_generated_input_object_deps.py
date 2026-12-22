"""Partial flip leaves stale Fortran ``.o`` entries in ``generated_inputs`` depends.

Source: benchmark/035-dftbplus/protocol.json (all 287/287 generated_inputs)
Log:    build_dftbplus/f2c_log/baseline.log (BUILD_FAIL)
Failure:
  ninja: error: 'external/ddcosmo/CMakeFiles/ddcosmo_objlib.dir/ddcosmo_core.F90.o',
  needed by 'src/dftbp/common/accuracy.f90', missing and no known rule to make it

Shape (minimal reproduction of the dftbplus baseline topology):

  external/ddlib/dd_core.F90 -- leaf MODULE, converted to C++ (PASS)
  src/app/consumer.F90       -- preprocessed into build/src/app/consumer.f90 via
                                a generated_inputs rule whose captured depends
                                list includes the Fortran object-lib member
                                external/ddlib/CMakeFiles/ddlib_objlib.dir/dd_core.F90.o;
                                stays Fortran because entry.f90 still uses it
  src/app/entry.f90          -- stays Fortran, uses consumer_mod

Root cause:
  In benchmark/035-dftbplus/dftbplus/build/build.ninja, the fypp rule for
  src/dftbp/common/accuracy.f90 had order-only deps on object-library targets
  (``|| external/ddcosmo/ddcosmo_objlib external/xmlf90/xmlf90_objlib``).
  protocol.json captured those members as concrete Fortran ``.o`` paths in
  ``generated_inputs[*]["depends"]``.

  When scripts_v2/edd/flip.py narrows the protocol in ``Selection.as_protocol``,
  it remaps converted stems in ``Product.object_ids`` but copies
  ``generated_inputs`` verbatim (line 271).  Once ``dd_core`` is compiled as
  ``obj/external/ddlib/dd_core.cpp.o``, the Fortran object rule disappears,
  so Ninja aborts with ``missing and no known rule to make it``.

Control:
  With ``dd_core`` left in Fortran, ``dd_core.F90.o`` exists in the graph and
  ``ninja -n`` succeeds (exit 0).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import scripts_v2  # noqa: E402,F401  (bootstraps src/ and ALCorpora/)

pytest.importorskip("alcorpora.private_protocol")
from alcorpora.flat_cmake import flat_cmake  # noqa: E402
from alcorpora.private_protocol import (  # noqa: E402
    TREE,
    CompileEntry,
    Product,
    Protocol,
)
from scripts_v2.edd.flip import reconcile_state, select  # noqa: E402
from scripts_v2.protocol_variant import (  # noqa: E402
    Deployment,
    cpp_driver,
    merge_variants,
    to_cpp,
)

DD_CORE = "external/ddlib/dd_core"
CONSUMER = "build/src/app/consumer"
ENTRY = "src/app/entry"
DD_CORE_OBJ = f"{TREE}/build/external/ddlib/CMakeFiles/ddlib_objlib.dir/dd_core.F90.o"


def _write_sources(corpus_dir: Path, cpp_root: Path) -> None:
    (corpus_dir / "external" / "ddlib").mkdir(parents=True, exist_ok=True)
    (corpus_dir / "src" / "app").mkdir(parents=True, exist_ok=True)
    (cpp_root / "external" / "ddlib").mkdir(parents=True, exist_ok=True)

    (corpus_dir / "external" / "ddlib" / "dd_core.F90").write_text(
        "module dd_core\n"
        "  implicit none\n"
        "contains\n"
        "  integer function dd_val()\n"
        "    dd_val = 7\n"
        "  end function dd_val\n"
        "end module dd_core\n",
        encoding="utf-8",
    )
    (corpus_dir / "src" / "app" / "consumer.F90").write_text(
        "module consumer_mod\n"
        "  implicit none\n"
        "contains\n"
        "  integer function consumer_val()\n"
        "    consumer_val = 42\n"
        "  end function consumer_val\n"
        "end module consumer_mod\n",
        encoding="utf-8",
    )
    (corpus_dir / "src" / "app" / "entry.f90").write_text(
        "program entry\n"
        "  use consumer_mod\n"
        "  implicit none\n"
        "  if (consumer_val() /= 42) stop 1\n"
        "  print *, 'PASS', consumer_val()\n"
        "end program entry\n",
        encoding="utf-8",
    )
    (cpp_root / "external" / "ddlib" / "dd_core.cpp").write_text(
        "// stub translated unit\n",
        encoding="utf-8",
    )


def _protocol(corpus_dir: Path) -> Protocol:
    dd_src = corpus_dir / "external" / "ddlib" / "dd_core.F90"
    consumer_in = corpus_dir / "src" / "app" / "consumer.F90"
    consumer_gen = f"{TREE}/build/src/app/consumer.f90"
    entry_src = corpus_dir / "src" / "app" / "entry.f90"

    consumer_obj = f"{TREE}/build/src/app/CMakeFiles/app.dir/consumer.f90.o"
    entry_obj = f"{TREE}/build/src/app/CMakeFiles/app.dir/entry.f90.o"

    generated_inputs = [
        {
            "output": consumer_gen,
            "command": f"cp '{consumer_in}' '{consumer_gen}'",
            "depends": [
                str(consumer_in),
                DD_CORE_OBJ,
            ],
        },
    ]
    compilation = [
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran -O2 -J{TREE}/build/mod -c {dd_src} -o {DD_CORE_OBJ}",
            file=str(dd_src),
            output=DD_CORE_OBJ,
            stem=DD_CORE,
            provides=("dd_core",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=(
                f"gfortran -O2 -J{TREE}/build/mod -c {consumer_gen} -o {consumer_obj}"
            ),
            file=consumer_gen,
            output=consumer_obj,
            stem=CONSUMER,
            provides=("consumer_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran -O2 -J{TREE}/build/mod -c {entry_src} -o {entry_obj}",
            file=str(entry_src),
            output=entry_obj,
            stem=ENTRY,
            uses=("consumer_mod",),
            language="fortran",
        ),
    ]
    products = [
        Product(
            output=f"{TREE}/build/app",
            kind="exe",
            stems=(DD_CORE, CONSUMER, ENTRY),
            object_ids=(DD_CORE_OBJ, consumer_obj, entry_obj),
            command=f"gfortran -O2 -o {TREE}/build/app @{{objects}}",
            directory=f"{TREE}/build",
        ),
    ]
    return Protocol(
        compilation=compilation,
        products=products,
        generated_inputs=generated_inputs,
        build={"module_dirs": [f"{TREE}/build/mod"]},
        comment="dftbplus generated_inputs stale object dependency repro",
    )


def _configure_and_dry_run(build_dir: Path) -> subprocess.CompletedProcess[str]:
    ninja_dir = build_dir / "build"
    cfg = subprocess.run(
        ["cmake", "-G", "Ninja", "-S", str(build_dir), "-B", str(ninja_dir)],
        capture_output=True,
        text=True,
    )
    assert cfg.returncode == 0, f"cmake failed:\n{cfg.stdout}\n{cfg.stderr}"
    return subprocess.run(
        ["ninja", "-C", str(ninja_dir), "-n"],
        capture_output=True,
        text=True,
    )


def _render_for_state(
    proto: Protocol,
    corpus_dir: Path,
    build_dir: Path,
    state: dict[str, str],
) -> tuple[Protocol, str]:
    dep = Deployment(
        tree=build_dir,
        cpp_root=f"{TREE}/cpp_candidates",
        runtime_include=str(REPO / "src" / "alforce"),
        corpus_root=str(corpus_dir),
    )
    mapping = to_cpp(proto, "gfortran->g++", dep)
    merged = merge_variants(proto, mapping.protocol)
    rec = reconcile_state(merged, state, default="fortran")
    selection = select(merged, rec.state, default="fortran")
    proto_out = selection.as_protocol(merged, object_map=mapping.object_map)
    cmake_path = Path(
        flat_cmake(
            proto_out,
            tree=build_dir,
            corpus=corpus_dir,
            extra_includes=[dep.runtime_include],
            cxx_driver=cpp_driver("gfortran->g++"),
        )
    )
    return proto_out, cmake_path.read_text(encoding="utf-8")


def test_partial_flip_drops_or_remaps_generated_input_object_deps(
    tmp_path: Path,
) -> None:
    """Converting dd_core must not leave a dead dd_core.F90.o dep in ninja."""
    if shutil.which("cmake") is None or shutil.which("ninja") is None:
        pytest.skip("cmake and ninja are required")

    corpus_dir = tmp_path / "corpus"

    # Control: pure Fortran build keeps dd_core.F90.o and its graph is valid.
    ctrl_dir = tmp_path / "ctrl"
    _write_sources(corpus_dir, ctrl_dir / "cpp_candidates")
    proto = _protocol(corpus_dir)
    _render_for_state(proto, corpus_dir, ctrl_dir, {})
    ctrl_res = _configure_and_dry_run(ctrl_dir)
    assert ctrl_res.returncode == 0, (
        f"pure Fortran control failed:\n{ctrl_res.stdout}\n{ctrl_res.stderr}"
    )

    # Repro: dd_core converted to C++, consumer stays Fortran.
    curr_dir = tmp_path / "curr"
    _write_sources(corpus_dir, curr_dir / "cpp_candidates")
    _proto_out, _cmake_text = _render_for_state(
        proto, corpus_dir, curr_dir, {DD_CORE: "PASS"}
    )

    curr_res = _configure_and_dry_run(curr_dir)
    assert curr_res.returncode == 0, (
        f"mixed build ninja graph failed:\n{curr_res.stdout}\n{curr_res.stderr}"
    )

    assert "dd_core.F90.o" not in _cmake_text, (
        "converted unit's Fortran object remained in emitted CMakeLists.txt"
    )
