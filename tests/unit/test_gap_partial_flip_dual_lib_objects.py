"""Partial flip of a dual static+shared library must not drop Product.object_ids.

Source: benchmark/026-bspline-fortran/bspline-fortran/src/bspline_module.f90
Log:    build_bspline_fortran/bisect_logs/024.log (BUILD_FAIL)

Root cause:
  When a corpus builds both a static archive (`lib*.a`, non-PIC objects) and
  a shared library (`lib*.so`, `-fPIC` objects) from the same Fortran stems,
  each stem has two Fortran `CompileEntry`s disambiguated by `Product.object_ids`.
  `protocol_variant.to_cpp` emits one `-fPIC` `.cpp.o` per converted stem.

  When ONE stem (`src/facade_mod`) is flipped to C++ while another (`src/base_mod`)
  remains in Fortran, `flat_cmake._member_entries` looks up every recorded
  object in `prod.object_ids`.  Because `src/facade_mod`'s captured Fortran
  `.f90.o` is no longer in the selected build, `by_object.get(...)` returns
  `None`, and `_member_entries` abandons `prod.object_ids` for the ENTIRE
  product — falling back to `[e2 for stem in prod.stems for e2 in by_stem[stem]]`.
  Every still-Fortran stem then contributes BOTH its static (non-PIC) `.o` and
  its shared (`-fPIC`) `.o` to both `libdemo.so` and `libdemo.a`, causing:
    - `multiple definition of '__base_mod_MOD_...'`
    - `relocation R_X86_64_PC32 ... can not be used when making a shared object`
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


def _dual_protocol(
    corpus_dir: Path, tree_dir: Path, *, dotted_shared: bool = False
) -> tuple[Protocol, Path]:
    """Build a 2-stem dual static+shared Fortran protocol and write protocol.json.

    *dotted_shared* records the shared library's facade object with an
    equivalent-but-un-normalised spelling (``src/./facade_mod.f90.o``), the
    shape a real compile database can produce.  It must resolve to the same
    unit the canonical spelling names.
    """
    base_src = corpus_dir / "src" / "base_mod.f90"
    facade_src = corpus_dir / "src" / "facade_mod.f90"

    base_static = f"{TREE}/build/CMakeFiles/demo-static.dir/src/base_mod.f90.o"
    base_shared = f"{TREE}/build/CMakeFiles/demo.dir/src/base_mod.f90.o"
    facade_static = f"{TREE}/build/CMakeFiles/demo-static.dir/src/facade_mod.f90.o"
    facade_shared = f"{TREE}/build/CMakeFiles/demo.dir/src/facade_mod.f90.o"
    if dotted_shared:
        # Same file by a different route: `src/./x.o` normalises to `src/x.o`.
        facade_shared = f"{TREE}/build/CMakeFiles/demo.dir/src/./facade_mod.f90.o"

    inc_flag = f"-I{corpus_dir / 'src'}"
    compilation = [
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc_flag} -O2 -J{TREE}/build/lib -c {base_src} -o {base_static}",
            file=str(base_src),
            output=base_static,
            stem="src/base_mod",
            provides=("base_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc_flag} -O2 -J{TREE}/build -fPIC -c {base_src} -o {base_shared}",
            file=str(base_src),
            output=base_shared,
            stem="src/base_mod",
            provides=("base_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc_flag} -O2 -J{TREE}/build/lib -c {facade_src} -o {facade_static}",
            file=str(facade_src),
            output=facade_static,
            stem="src/facade_mod",
            provides=("facade_mod",),
            uses=("base_mod",),
            language="fortran",
        ),
        CompileEntry(
            directory=f"{TREE}/build",
            command=f"gfortran {inc_flag} -O2 -J{TREE}/build -fPIC -c {facade_src} -o {facade_shared}",
            file=str(facade_src),
            output=facade_shared,
            stem="src/facade_mod",
            provides=("facade_mod",),
            uses=("base_mod",),
            language="fortran",
        ),
    ]
    products = [
        Product(
            output=f"{TREE}/build/lib/libdemo.a",
            kind="archive",
            shared=False,
            stems=("src/base_mod", "src/facade_mod"),
            object_ids=(base_static, facade_static),
            command=f"ar qc {TREE}/build/lib/libdemo.a @{{objects}} && ranlib {TREE}/build/lib/libdemo.a",
            directory=f"{TREE}/build",
        ),
        Product(
            output=f"{TREE}/build/lib/libdemo.so",
            kind="archive",
            shared=True,
            stems=("src/base_mod", "src/facade_mod"),
            object_ids=(base_shared, facade_shared),
            command=f"gfortran -fPIC -O2 -shared -o {TREE}/build/lib/libdemo.so @{{objects}}",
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
        comment="dual static+shared partial-flip repro",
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


def test_partial_flip_dual_static_shared_product_selects_one_object_per_stem(
    tmp_path: Path,
) -> None:
    """Partial flip must keep static objects in libdemo.a and PIC objects in libdemo.so."""
    corpus_dir = tmp_path / "corpus"
    (corpus_dir / "src").mkdir(parents=True)
    (corpus_dir / "src" / "base_mod.f90").write_text(
        "module base_mod\nend module base_mod\n", encoding="utf-8"
    )
    (corpus_dir / "src" / "facade_mod.f90").write_text(
        "module facade_mod\n  use base_mod\nend module facade_mod\n", encoding="utf-8"
    )

    build_dir = tmp_path / "curr"
    proto, proto_path = _dual_protocol(corpus_dir, tmp_path)
    cfg = Deployment(
        tree=build_dir,
        cpp_root=f"{TREE}/cpp_candidates",
        runtime_include=str(REPO / "src" / "alforce"),
        corpus_root=str(corpus_dir),
    )
    cpp_proto = to_cpp(proto, "gfortran->g++", cfg).protocol
    merged = merge_variants(proto, cpp_proto)
    state = {"src/facade_mod": "WIP", "src/base_mod": "TODO"}
    rec = reconcile_state(merged, state, default="fortran")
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
    assert len(so_deps) == 2, f"expected 1 object per stem in libdemo.so, got: {so_deps}"
    assert any("demo.dir/src/base_mod.f90.o" in d for d in so_deps), so_deps
    assert not any("demo-static.dir" in d for d in so_deps), so_deps
    assert any("obj/src/facade_mod.cpp.o" in d for d in so_deps), so_deps

    a_deps = _product_depends(cmake_text, "/lib/libdemo.a")
    assert len(a_deps) == 2, f"expected 1 object per stem in libdemo.a, got: {a_deps}"
    assert any("demo-static.dir/src/base_mod.f90.o" in d for d in a_deps), a_deps
    assert not any("CMakeFiles/demo.dir/" in d for d in a_deps), a_deps
    assert any("obj/src/facade_mod.cpp.o" in d for d in a_deps), a_deps


def test_partial_flip_resolves_equivalent_object_spellings(
    tmp_path: Path,
) -> None:
    """A `./`-spelled recorded object is the SAME object, not an unresolvable one.

    The flip and the linker generator must share one object-identity rule: the
    shared product records `.../demo.dir/src/./facade_mod.f90.o`, which is the
    entry `.../demo.dir/src/facade_mod.f90.o`.  If the flip misses that (raw
    string compare against a normalised key), it leaves the recorded Fortran
    object in place for the converted stem, `flat_cmake._member_entries`
    cannot resolve it, abandons `object_ids` for the whole product, and the
    shared link pulls in BOTH the static and the PIC build of `base_mod`.
    """
    corpus_dir = tmp_path / "corpus"
    (corpus_dir / "src").mkdir(parents=True)
    (corpus_dir / "src" / "base_mod.f90").write_text(
        "module base_mod\nend module base_mod\n", encoding="utf-8"
    )
    (corpus_dir / "src" / "facade_mod.f90").write_text(
        "module facade_mod\n  use base_mod\nend module facade_mod\n", encoding="utf-8"
    )

    build_dir = tmp_path / "curr"
    proto, proto_path = _dual_protocol(corpus_dir, tmp_path, dotted_shared=True)
    cfg = Deployment(
        tree=build_dir,
        cpp_root=f"{TREE}/cpp_candidates",
        runtime_include=str(REPO / "src" / "alforce"),
        corpus_root=str(corpus_dir),
    )
    cpp_proto = to_cpp(proto, "gfortran->g++", cfg).protocol
    merged = merge_variants(proto, cpp_proto)
    state = {"src/facade_mod": "WIP", "src/base_mod": "TODO"}
    rec = reconcile_state(merged, state, default="fortran")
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
    assert len(so_deps) == 2, f"expected 1 object per stem in libdemo.so, got: {so_deps}"
    assert any("demo.dir/src/base_mod.f90.o" in d for d in so_deps), so_deps
    assert not any("demo-static.dir" in d for d in so_deps), so_deps
    assert any("obj/src/facade_mod.cpp.o" in d for d in so_deps), so_deps

    a_deps = _product_depends(cmake_text, "/lib/libdemo.a")
    assert len(a_deps) == 2, f"expected 1 object per stem in libdemo.a, got: {a_deps}"
    assert any("demo-static.dir/src/base_mod.f90.o" in d for d in a_deps), a_deps
    assert not any("CMakeFiles/demo.dir/" in d for d in a_deps), a_deps
    assert any("obj/src/facade_mod.cpp.o" in d for d in a_deps), a_deps


def test_partial_flip_dual_static_shared_product_links_cleanly_end_to_end(
    tmp_path: Path,
) -> None:
    """Real gfortran+g++ link must succeed when 1 of 2 dual-lib stems is flipped."""
    corpus_dir = tmp_path / "corpus"
    src_dir = corpus_dir / "src"
    src_dir.mkdir(parents=True)
    (src_dir / "base_mod.f90").write_text(
        "module base_mod\n"
        "  implicit none\n"
        "  type :: box_t\n"
        "    integer :: n = 7\n"
        "  contains\n"
        "    procedure :: val => box_val\n"
        "  end type box_t\n"
        "contains\n"
        "  integer function box_val(this)\n"
        "    class(box_t), intent(in) :: this\n"
        "    box_val = this%n\n"
        "  end function box_val\n"
        "end module base_mod\n",
        encoding="utf-8",
    )
    (src_dir / "facade_mod.f90").write_text(
        "module facade_mod\n"
        "  use base_mod\n"
        "  implicit none\n"
        "  public\n"
        "end module facade_mod\n",
        encoding="utf-8",
    )

    cpp_candidates = tmp_path / "cpp_candidates"
    conv = subprocess.run(
        [
            sys.executable,
            str(REPO / "scripts_v2" / "run_pipeline.py"),
            str(src_dir / "base_mod.f90"),
            str(src_dir / "facade_mod.f90"),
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
    assert (cpp_candidates / "src" / "facade_mod.cpp").is_file()

    build_dir = tmp_path / "curr"
    _, proto_path = _dual_protocol(corpus_dir, tmp_path)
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
        {"stem_status": {"src/facade_mod.f90": "WIP", "src/base_mod.f90": "TODO"}},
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
