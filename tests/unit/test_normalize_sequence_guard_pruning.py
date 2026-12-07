"""Regression test for dead-arm pruning and statement flush during normalization."""

from __future__ import annotations

import time
from pathlib import Path

from alforce.hir.source_event_builder import (
    build_source_event_bundle,
    token_dag_from_source_bundle,
)
from alforce.hir.source_model import SourceChoice


def test_consecutive_guarded_macro_calls_do_not_explode(tmp_path: Path) -> None:
    """Repeated #ifdef-defined macro calls under one atom must stay linear, not 2^N."""
    hdr = tmp_path / "macros.h"
    hdr.write_text(
        "#ifdef USE_ALT\n"
        "#define FOO FOO_ALT\n"
        "#endif\n",
        encoding="utf-8",
    )
    calls = "\n".join("      CALL FOO(X)" for _ in range(25))
    src = tmp_path / "sub.f"
    src.write_text(
        "#include \"macros.h\"\n"
        "      SUBROUTINE SUB(X)\n"
        "      INTEGER X\n"
        f"{calls}\n"
        "      END\n",
        encoding="utf-8",
    )

    def resolve_inc(name: str, _from: str) -> str | None:
        cand = tmp_path / name
        return str(cand) if cand.exists() else None

    def load_src(path: str) -> str:
        return Path(path).read_text(encoding="utf-8")

    t0 = time.perf_counter()
    bundle = build_source_event_bundle(
        src.read_text(encoding="utf-8"),
        str(src),
        resolve_inc,
        load_src,
        fixed_form=True,
    )
    dag = token_dag_from_source_bundle(bundle, fixed_form=True)
    elapsed = time.perf_counter() - t0

    assert elapsed < 1.0, f"normalization took too long: {elapsed:.3f}s"
    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(choices) <= 25
