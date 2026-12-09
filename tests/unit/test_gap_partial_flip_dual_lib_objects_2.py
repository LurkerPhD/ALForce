"""A partial flip of a dual static+shared library duplicates every remaining
Fortran object once a CONVERTED CONSUMER CLOSURE is present.

Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_module.f90
Log:    build_bspline_fortran/f2c_log/src/bspline_module.log (BUILD_FAIL)
Prod cycle: bspline_module   Failure: BUILD_FAIL

Shape (the production shape, which is what this case pins):

  src/leaf_mod.f90    -- a MODULE, stays Fortran (its consumers still need .mod)
  src/mid_mod.f90     -- a MODULE, converted to C++; uses leaf_mod
  test/driver_test.f90-- an EXECUTABLE, converted to C++; uses mid_mod, leaf_mod

  libdemo.a   archive, non-shared, object_ids = the two STATIC (non-PIC) objects
  libdemo.so  archive, shared,      object_ids = the two PIC objects
  driver_test exe,     links its own object + libdemo.a

The converted test executable is what makes mid_mod convertible at all: a
converted unit emits no Fortran ``.mod``, so a still-Fortran consumer would
force it back to Fortran.  This is the bspline-fortran topology (the test
programs are converted first, then the module they use).

Root cause (the same one recorded by
``test_gap_partial_flip_dual_lib_objects.py``; this case adds the consumer
closure and the executable product of the real corpus):

  ``flat_cmake._member_entries`` resolves each ``Product.object_ids`` entry
  through ``by_object``.  Each library records ``src/mid_mod``'s own Fortran
  object (``...-static.dir/...mid_mod.f90.o`` for libdemo.a,
  ``...demo.dir/...mid_mod.f90.o`` for libdemo.so); after conversion the
  selection produces a single ``obj/src/mid_mod.cpp.o`` instead, so that
  product's recorded identity is no longer in ``by_object`` (measured: the
  other recorded identity, leaf's, IS found — the miss is mid's).  One miss
  makes ``_member_entries`` abandon the recorded identities for the WHOLE
  product and fall back to ``by_stem``, which returns EVERY form of every
  stem.  The still-Fortran ``leaf_mod`` then contributes both its static
  (non-PIC) object and its PIC object to the same product, and the link dies
  with:

      multiple definition of `__leaf_mod_MOD_...'
      relocation R_X86_64_PC32 ... can not be used when making a shared object

Control (measured on the real protocol): with ``src/bspline_module`` left in
Fortran, the shared library's dependencies are exactly six PIC objects, one per
stem.  Converting it alone turns them into twelve (six static + six PIC), so
the duplication is triggered by THIS stem's conversion, not by an earlier one.

Fortran: PASS (the fixture compiles and links with gfortran; the reference
               build's products each hold one object per stem)
alforce: FAIL (BUILD_FAIL: duplicated objects make the .so link fail)
"""

from __future__ import annotations

import json
import re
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
from scripts_v2.edd.generic_builder import CorpusLayout, GenericBuilder  # noqa: E402
from scripts_v2.protocol_variant import (  # noqa: E402
    Deployment,
    merge_variants,
    to_cpp,
)

LEAF = "src/leaf_mod"
MID = "src/mid_mod"
DRIVER = "test/driver_test"


def _closure_protocol(corpus_dir: Path, tree_dir: Path) -> tuple[Protocol, Path]:
    """A 3-stem dual static+shared protocol whose converted stem has a
    converted consumer executable — the bspline-fortran topology."""
    leaf_src = corpus_dir / "src" / "leaf_mod.f90"
    mid_src = corpus_dir / "src" / "mid_mod.f90"
    driver_src = corpus_dir / "test" / "driver_test.f90"

    leaf_static = f"{TREE}/build/CMakeFiles/demo-static.dir/src/leaf_mod.f90.o"
    leaf_shared = f"{TREE}/build/CMakeFiles/demo.dir/src/leaf_mod.f90.o"
    mid_static = f"{TREE}/build/CMakeFiles/demo-static.dir/src/mid_mod.f90.o"
    mid_shared = f"{TREE}/build/CMakeFiles/demo.dir/src/mid_mod.f90.o"
    driver_obj = f"{TREE}/build/CMakeFiles/driver_test.dir/test/driver_test.f90.o"

    inc = f"-I{corpus_dir / 'src'}"
    compilation = [
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc} -O2 -J{TREE}/build/lib -c {leaf_src} -o {leaf_static}",
            file=str(leaf_src),
            output=leaf_static,
            stem=LEAF,
            provides=("leaf_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc} -O2 -J{TREE}/build -fPIC -c {leaf_src} -o {leaf_shared}",
            file=str(leaf_src),
            output=leaf_shared,
            stem=LEAF,
            provides=("leaf_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc} -O2 -J{TREE}/build/lib -c {mid_src} -o {mid_static}",
            file=str(mid_src),
            output=mid_static,
            stem=MID,
            provides=("mid_mod",),
            uses=("leaf_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc} -O2 -J{TREE}/build -fPIC -c {mid_src} -o {mid_shared}",
            file=str(mid_src),
            output=mid_shared,
            stem=MID,
            provides=("mid_mod",),
            uses=("leaf_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=(f"gfortran {inc} -O2 -J{TREE}/build -c {driver_src} "
                     f"-o {driver_obj}"),
            file=str(driver_src),
            output=driver_obj,
            stem=DRIVER,
            uses=("mid_mod", "leaf_mod"),
            language="fortran",
        ),
    ]
    products = [
        Product(
            output=f"{TREE}/build/lib/libdemo.a",
            kind="archive",
            shared=False,
            stems=(LEAF, MID),
            object_ids=(leaf_static, mid_static),
            command=(f"ar qc {TREE}/build/lib/libdemo.a @{{objects}} "
                     f"&& ranlib {TREE}/build/lib/libdemo.a"),
            directory=f"{TREE}/build",
        ),
        Product(
            output=f"{TREE}/build/lib/libdemo.so",
            kind="archive",
            shared=True,
            stems=(LEAF, MID),
            object_ids=(leaf_shared, mid_shared),
            command=f"gfortran -fPIC -O2 -shared -o {TREE}/build/lib/libdemo.so @{{objects}}",
            directory=f"{TREE}/build",
        ),
        Product(
            output=f"{TREE}/build/driver_test",
            kind="exe",
            stems=(DRIVER,),
            object_ids=(driver_obj,),
            libs=(f"{TREE}/build/lib/libdemo.a",),
            command=(f"gfortran -O2 -o {TREE}/build/driver_test @{{objects}} "
                     f"{TREE}/build/lib/libdemo.a"),
            directory=f"{TREE}/build",
        ),
    ]
    proto = Protocol(
        compilation=compilation,
        products=products,
        build={
            "module_dirs": [f"{TREE}/build", f"{TREE}/build/lib"],
            "include_dirs": [str(corpus_dir / "src"), f"{TREE}/build/lib"],
        },
        comment="partial-flip dual-lib consumer-closure repro",
    )
    proto_path = tree_dir / "protocol.json"
    proto_path.parent.mkdir(parents=True, exist_ok=True)
    proto_path.write_text(
        json.dumps(
            {
                "protocol_version": 1,
                "compile_commands": [e.to_json() for e in compilation],
                "products": [p.to_json() for p in products],
                "build": proto.build,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return proto, proto_path


def _product_depends(cmake_text: str, output_suffix: str) -> list[str]:
    m = re.search(
        rf'add_custom_command\(OUTPUT "[^"]*{re.escape(output_suffix)}"(.*?)VERBATIM\)',
        cmake_text,
        re.S,
    )
    assert m, f"missing add_custom_command for {output_suffix}"
    return re.findall(r'DEPENDS "([^"]+)"', m.group(1))


def _write_sources(corpus_dir: Path) -> None:
    (corpus_dir / "src").mkdir(parents=True, exist_ok=True)
    (corpus_dir / "test").mkdir(parents=True, exist_ok=True)
    (corpus_dir / "src" / "leaf_mod.f90").write_text(
        "module leaf_mod\n"
        "  implicit none\n"
        "contains\n"
        "  integer function leaf_val()\n"
        "    leaf_val = 7\n"
        "  end function leaf_val\n"
        "end module leaf_mod\n",
        encoding="utf-8",
    )
    (corpus_dir / "src" / "mid_mod.f90").write_text(
        "module mid_mod\n"
        "  use leaf_mod\n"
        "  implicit none\n"
        "contains\n"
        "  integer function mid_val()\n"
        "    mid_val = leaf_val() + 1\n"
        "  end function mid_val\n"
        "end module mid_mod\n",
        encoding="utf-8",
    )
    (corpus_dir / "test" / "driver_test.f90").write_text(
        "program driver_test\n"
        "  use mid_mod\n"
        "  use leaf_mod\n"
        "  implicit none\n"
        "  integer :: got\n"
        "  got = mid_val()\n"
        "  if (got /= 8) then\n"
        "    print *, 'FAIL got ', got\n"
        "    stop 1\n"
        "  end if\n"
        "  print *, 'PASS', got\n"
        "end program driver_test\n",
        encoding="utf-8",
    )


def test_partial_flip_dual_lib_with_consumer_closure_keeps_one_object_per_stem(
    tmp_path: Path,
) -> None:
    """libdemo.a gets the static object + the cpp object; libdemo.so the PIC one."""
    corpus_dir = tmp_path / "corpus"
    _write_sources(corpus_dir)

    build_dir = tmp_path / "curr"
    proto, _proto_path = _closure_protocol(corpus_dir, tmp_path)
    cfg = Deployment(
        tree=build_dir,
        cpp_root=f"{TREE}/cpp_candidates",
        runtime_include=str(REPO / "src" / "alforce"),
        corpus_root=str(corpus_dir),
    )
    cpp_proto = to_cpp(proto, "gfortran->g++", cfg).protocol
    merged = merge_variants(proto, cpp_proto)
    state = {MID: "WIP", DRIVER: "PASS", LEAF: "TODO"}
    rec = reconcile_state(merged, state, default="fortran")
    assert rec.demoted == [], f"unexpected demotion: {rec.demoted}"
    sel = select(merged, rec.state, default="fortran")

    cmake_path = Path(
        flat_cmake(
            sel.as_protocol(merged),
            tree=build_dir,
            corpus=corpus_dir,
            extra_includes=[str(REPO / "src" / "alforce")],
            cxx_driver="g++",
        )
    )
    cmake_text = cmake_path.read_text(encoding="utf-8")

    so_deps = _product_depends(cmake_text, "/lib/libdemo.so")
    assert len(so_deps) == 2, (
        f"expected 1 object per stem in libdemo.so, got: {so_deps}")
    assert any("demo.dir/src/leaf_mod.f90.o" in d for d in so_deps), so_deps
    assert not any("demo-static.dir" in d for d in so_deps), so_deps
    assert any("mid_mod.cpp.o" in d for d in so_deps), so_deps

    a_deps = _product_depends(cmake_text, "/lib/libdemo.a")
    assert len(a_deps) == 2, (
        f"expected 1 object per stem in libdemo.a, got: {a_deps}")
    assert any("demo-static.dir/src/leaf_mod.f90.o" in d for d in a_deps), a_deps
    assert not any("CMakeFiles/demo.dir/" in d for d in a_deps), a_deps
    assert any("mid_mod.cpp.o" in d for d in a_deps), a_deps

    exe_deps = _product_depends(cmake_text, "/build/driver_test")
    assert any("driver_test.cpp.o" in d for d in exe_deps), exe_deps
    assert any("libdemo.a" in d for d in exe_deps), exe_deps


def test_partial_flip_dual_lib_with_consumer_closure_links_cleanly_end_to_end(
    tmp_path: Path,
) -> None:
    """Real gfortran+g++ link must succeed with the consumer closure converted."""
    corpus_dir = tmp_path / "corpus"
    _write_sources(corpus_dir)
    src_dir = corpus_dir / "src"

    cpp_candidates = tmp_path / "cpp_candidates"
    conv = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts_v2" / "run_pipeline.py"),
            str(src_dir / "mid_mod.f90"),
            str(corpus_dir / "test" / "driver_test.f90"),
            "--tree-root",
            str(corpus_dir),
            "-o",
            str(cpp_candidates),
            "-q",
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert conv.returncode == 0, f"run_pipeline failed:\n{conv.stdout}\n{conv.stderr}"
    assert (cpp_candidates / "src" / "mid_mod.cpp").is_file()

    build_dir = tmp_path / "curr"
    _, proto_path = _closure_protocol(corpus_dir, tmp_path)
    layout = CorpusLayout(
        target_dir=tmp_path,
        config_dir=tmp_path,
        protocol_fortran=str(proto_path),
        cpp_root=f"{TREE}/cpp_candidates",
        runtime_include=str(REPO / "src" / "alforce"),
        corpus_root=str(corpus_dir),
        driver_pair="gfortran->g++",
    )
    builder = GenericBuilder(layout)
    fflags, cxxflags = builder._get_flags("release")
    ok, output = builder._build_mixed(
        build_dir,
        {"stem_status": {MID + ".f90": "WIP", DRIVER + ".f90": "PASS",
                         LEAF + ".f90": "TODO"}},
        jobs=2,
        fflags=fflags,
        cxxflags=cxxflags,
        clean=True,
        incremental=False,
        cpp_candidates_dir=cpp_candidates,
    )
    assert ok, f"mixed dual-lib build failed:\n{output}"
    assert (build_dir / "build" / "lib" / "libdemo.a").is_file()
    assert (build_dir / "build" / "lib" / "libdemo.so").is_file()
