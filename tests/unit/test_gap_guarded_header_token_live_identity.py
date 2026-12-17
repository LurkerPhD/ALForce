"""Regression test for live SourceToken DAG procedure header deduplication.

Provenance:
  - benchmark/029-netcdf-fortran/netcdf-fortran/nf_test/util.F
    (two ``FUNCTION hash(type, rank, index)`` branches inside ``#ifdef
    USE_EXTREME_NUMBERS`` / ``#else`` after an included guarded header, run
    in-memory via ``_resolve_and_build_models`` alongside compile-commands
    candidate sets).

Observed failure:
  ``source_dummy_params`` keyed ``header_tokens`` by Python object identity
  ``id(tok)``. When the live ``SourceTokenDAG`` carries multiple copies of a
  header token across rescan/normalized branches (sharing the exact semantic
  ``OriginID`` and ``spelling``), ``len(header_tokens) > 1`` falsely raises
  ``ValueError: procedure header has no exact SourceToken identity``.
"""

from __future__ import annotations

from pathlib import Path

from alforce.hir.source_program_builder import build_source_program
from alforce.parser.guarded import parse_token_dag
from alforce.steps.step2_preproc import _resolve_and_build_models


_HEADER = """\
#ifndef H_GUARD
#define H_GUARD
#define NGATTS 6
#endif
      INTEGER GATT(NGATTS)
"""

_SOURCE = """\
      SUBROUTINE S1()
#include "h.inc"
      GATT = 1
      END
#ifdef USE_EXTREME
      FUNCTION HASH(X, Y)
#include "h.inc"
      DOUBLEPRECISION HASH
      INTEGER X, Y
      GATT = X + Y
      HASH = X
      END
#else
      FUNCTION HASH(X, Y)
#include "h.inc"
      DOUBLEPRECISION HASH
      INTEGER X, Y
      GATT = X - Y
      HASH = Y
      END
#endif
"""


def test_live_dag_header_tokens_deduplicate_by_origin_and_spelling(tmp_path: Path):
    (tmp_path / "h.inc").write_text(_HEADER, encoding="utf-8")
    src = tmp_path / "util_live_header.F"
    src.write_text(_SOURCE, encoding="utf-8")

    candidate_sets = [{
        "candidate_set_id": "cs1",
        "compiler": "gfortran",
        "operations": ["-DNCBYTE_T=byte"],
        "candidate_source_kind": "compile_commands",
        "candidate_source_path": str(tmp_path / "protocol.json"),
        "candidate_source_digest": "d1",
        "candidate_universe_complete": False,
    }]
    bundle, dag, is_free = _resolve_and_build_models(
        {
            "id": "util_live_header",
            "path": str(src),
            "flags": {"defines": [], "include_dirs": [str(tmp_path)]},
            "external_macro_candidate_sets": candidate_sets,
        },
        [str(tmp_path)],
        "gfortran",
    )
    syntax = parse_token_dag(dag, source_path=str(src), free_format=is_free)
    prog = build_source_program(syntax, bundle, dag)
    assert prog.nodes
