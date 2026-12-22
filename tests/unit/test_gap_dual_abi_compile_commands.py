"""Dual-ABI compile_commands entries for the same source must not overwrite each other.

Provenance:
  - ``build_nceplibs_w3emc/bisect_logs/007.log`` (stem ``test_fparser``):
    ``ctest`` exited 8 with 1 failing test out of 163 (``test_fparser_4`` exits
    with ``STOP 1`` while ``test_fparser_d`` exits 0).  The remaining 162
    ``CRASHED ... (suite exited 8)`` lines reflect the suite exit status, not
    individual crashes.
  - ``benchmark/024-nceplibs-w3emc/protocol.json`` builds all 194 Fortran files
    twice: once without ``-fdefault-real-8`` (``w3emc_4`` / ``test_fparser_4``,
    ``real(4)``) and once with ``-fdefault-real-8`` (``w3emc_d`` /
    ``test_fparser_d``, ``real(8)``).
  - ``alforce.pipeline._split_paths_by_abi_group`` builds a single
    ``{path: (int_width, real_width)}`` dict and ``alforce.compile_commands.
    compile_command_maps`` builds a single ``{path: FileCompileFlags}`` dict,
    so the second (``-fdefault-real-8``) entry silently overwrites the first
    (``real_width=4``) entry.  As a result, ``cpp_candidates/tests/
    test_fparser.cpp`` is emitted with ``f2c::array<f2c_r8>`` and ``tinyreal``
    for ``real(8)`` only, causing an ABI mismatch (``STOP 1``) when linked
    against Fortran ``libw3emc_4.a`` (``real(4)``).
  - Furthermore, ``pipeline.py`` runs every ABI shard into the same
    ``output_dir``, so even keeping both groups in ``_split_paths_by_abi_group``
    would overwrite the first shard's ``.cpp`` unless outputs are isolated per
    ABI variant.
  - Downstream note (outside ``src/``): ``scripts_v2/protocol_variant.py`` also
    maps both ``_4`` and ``_d`` builds of a source to a single
    ``obj/.../<stem>.cpp.o`` and drops the second build, so running
    ``nceplibs-w3emc`` end-to-end requires per-ABI object isolation in the
    replay harness as well (a single ``.cpp.o`` cannot satisfy both
    ``libw3emc_4.a`` and ``libw3emc_d.a``).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from alforce.pipeline import STEP_INDEX, _split_paths_by_abi_group  # noqa: E402

CALLER_SRC = """\
program sample_caller
  implicit none
  real :: rarg(4)
  real, parameter :: tinyreal = tiny(1.0)
  rarg = -1.0
  call ext_fill(rarg)
  if (any(abs(rarg - 2.0) > tinyreal)) stop 1
end program sample_caller
"""

CALLEE_SRC = """\
      SUBROUTINE EXT_FILL(RARG)
      REAL RARG(4)
      RARG = 2.0
      END
"""


def _write_dual_abi_case(tmp_path: Path) -> tuple[Path, list[Path]]:
    callee = tmp_path / "ext_fill.f"
    caller = tmp_path / "sample_caller.f90"
    callee.write_text(CALLEE_SRC, encoding="utf-8")
    caller.write_text(CALLER_SRC, encoding="utf-8")
    entries = [
        {
            "directory": str(tmp_path),
            "file": str(callee),
            "arguments": ["gfortran", "-c", callee.name, "-o", "ext_fill_4.o"],
        },
        {
            "directory": str(tmp_path),
            "file": str(callee),
            "arguments": [
                "gfortran", "-fdefault-real-8", "-c", callee.name, "-o", "ext_fill_d.o",
            ],
        },
        {
            "directory": str(tmp_path),
            "file": str(caller),
            "arguments": ["gfortran", "-c", caller.name, "-o", "sample_caller_4.o"],
        },
        {
            "directory": str(tmp_path),
            "file": str(caller),
            "arguments": [
                "gfortran", "-fdefault-real-8", "-c", caller.name, "-o", "sample_caller_d.o",
            ],
        },
    ]
    cc_path = tmp_path / "compile_commands.json"
    cc_path.write_text(json.dumps(entries), encoding="utf-8")
    return cc_path, [callee, caller]


def test_split_paths_by_abi_group_preserves_both_real_widths(tmp_path: Path) -> None:
    """Both (4, 4) and (4, 8) entries for the same files must appear in ABI groups."""
    cc_path, sources = _write_dual_abi_case(tmp_path)
    args = argparse.Namespace(
        int8=False,
        real8=False,
        compile_commands=str(cc_path),
        compile_commands_tree_root=None,
        compile_commands_corpus_root=None,
        step=None,
    )
    groups = _split_paths_by_abi_group(
        args,
        [str(src) for src in sources],
        0,
        STEP_INDEX["transpile"],
    )
    by_abi = {
        abi: {os.path.normpath(path) for path in paths}
        for abi, paths in groups
    }
    expected = {os.path.normpath(str(src)) for src in sources}
    assert (4, 4) in by_abi and expected.issubset(by_abi[(4, 4)]), (
        f"missing (4, 4) ABI group for dual-ABI sources: {by_abi}"
    )
    assert (4, 8) in by_abi and expected.issubset(by_abi[(4, 8)]), (
        f"missing (4, 8) ABI group for dual-ABI sources: {by_abi}"
    )


def test_pipeline_emits_both_real4_and_real8_for_dual_abi_sources(tmp_path: Path) -> None:
    """Transpiling dual-ABI sources must preserve both f2c_r4 and f2c_r8 outputs."""
    cc_path, sources = _write_dual_abi_case(tmp_path)
    out_dir = tmp_path / "out"
    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts_v2" / "run_pipeline.py"),
            "--to-step", "transpile",
            "--fc", "gfortran",
            "--compile-commands", str(cc_path),
            "-o", str(out_dir),
            *(str(src) for src in sources),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    caller_cpps = [
        path for path in out_dir.rglob("*.cpp")
        if "runtime" not in path.parts and "sample_caller" in path.name
    ]
    texts = [path.read_text(encoding="utf-8") for path in caller_cpps]
    has_r4 = any("f2c::array<f2c_r4>" in text for text in texts)
    has_r8 = any("f2c::array<f2c_r8>" in text for text in texts)
    assert has_r4 and has_r8, (
        "expected both f2c_r4 and f2c_r8 emitted units for dual-ABI source "
        f"(has_r4={has_r4}, has_r8={has_r8}, files={caller_cpps})\n"
        f"{result.stdout[-800:]}"
    )


def test_split_paths_by_abi_group_handles_use_continuation_semicolons_and_comments(
    tmp_path: Path,
) -> None:
    """R4: free/fixed continuations, semicolons, and comments must not hide USE deps."""
    from alforce.pipeline import _split_paths_by_abi_group_with_overlap

    args = argparse.Namespace(
        int8=False,
        real8=False,
        compile_commands=None,
        compile_commands_tree_root=None,
        compile_commands_corpus_root=None,
        step=None,
    )
    provider = tmp_path / "p.f90"
    transitive = tmp_path / "t.f90"
    fake = tmp_path / "fake.f90"
    consumer = tmp_path / "q.f90"
    fixed_consumer = tmp_path / "qf.f"

    transitive.write_text(
        "module tmod\n  integer, parameter :: k = 2\nend module tmod\n",
        encoding="utf-8",
    )
    fake.write_text(
        "module fake_mod\n  integer, parameter :: f = 0\nend module fake_mod\n",
        encoding="utf-8",
    )
    provider.write_text(
        "module m\n  use tmod\n  integer, parameter :: n = 1\nend module m\n",
        encoding="utf-8",
    )
    fixed_consumer.write_text(
        "      PROGRAM QF\n"
        "      USE\n"
        "     + M\n"
        "      PRINT *, N\n"
        "      END\n",
        encoding="utf-8",
    )

    entries = [
        {"file": str(transitive), "directory": str(tmp_path), "arguments": ["gfortran", "-c", "t.f90"]},
        {"file": str(fake), "directory": str(tmp_path), "arguments": ["gfortran", "-c", "fake.f90"]},
        {"file": str(provider), "directory": str(tmp_path), "arguments": ["gfortran", "-c", "p.f90"]},
        {"file": str(consumer), "directory": str(tmp_path), "arguments": ["gfortran", "-fdefault-real-8", "-c", "q.f90"]},
        {"file": str(fixed_consumer), "directory": str(tmp_path), "arguments": ["gfortran", "-fdefault-real-8", "-c", "qf.f"]},
    ]
    cc_path = tmp_path / "compile_commands.json"
    cc_path.write_text(json.dumps(entries), encoding="utf-8")
    args.compile_commands = str(cc_path)

    for snippet in (
        "use &\n  ! comment inside continuation\n  & m\n",
        "integer :: z; use m ! use fake_mod\n",
    ):
        consumer.write_text(
            f"program q\n  {snippet}  implicit none\n  print *, n\nend program q\n",
            encoding="utf-8",
        )
        groups, _ = _split_paths_by_abi_group_with_overlap(
            args,
            [str(transitive), str(fake), str(provider), str(consumer)],
            0,
            STEP_INDEX["transpile"],
        )
        r8_names = {Path(p).name for p in dict(groups)[(4, 8)]}
        assert {"q.f90", "p.f90", "t.f90"} <= r8_names, (snippet, r8_names)
        assert "fake.f90" not in r8_names, (snippet, r8_names)

    groups_fixed, _ = _split_paths_by_abi_group_with_overlap(
        args,
        [str(transitive), str(fake), str(provider), str(fixed_consumer)],
        0,
        STEP_INDEX["transpile"],
    )
    r8_fixed = {Path(p).name for p in dict(groups_fixed)[(4, 8)]}
    assert {"qf.f", "p.f90", "t.f90"} <= r8_fixed, r8_fixed
    assert "fake.f90" not in r8_fixed, r8_fixed
