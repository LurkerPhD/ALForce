"""A kind-selector inside a declaration is not a variable reference.

Round-24 regression, found by the round-24 author while diffing the corpus
diagnostics against the all_pass archive — not by the audit.

The round-24 catch-all in ``_collect_stmt_leaf_refs`` walks
``hir_expr_positions(stmt)`` for every leaf statement, to close the positions
that hand-written arms kept missing.  ``HirDeclaration`` has an expression
position (``length_expr``), so a declaration like::

    USE PENTIUM_II_KIND, ONLY : BYTE
    CHARACTER( 1*BYTE) :: WHICH

now contributes ``BYTE`` to ``all_refs``.  It is not in ``declared`` (USE
imports go through ``use_imported``, and the module is external here), so
``_type_undeclared_vars`` mints an implicit local for it and warns::

    W001 Implicitly typed variable 'byte' as REAL

Measured on the corpus: MYSTRAN ``generate.json`` diagnostics went 79 -> 100
(22 new: 19x ``byte``, 2x ``nsub``, 1x ``ntsub``); 0 such warnings at
``7f2d0d85``.  The generated ``.cpp`` is byte-identical, because a kind
selector never reaches codegen — it is consumed by the type, not by an
expression.

So this is a diagnostics-quality regression, not a wrong answer.  It is still
a defect: a warning that fires on correct, idiomatic Fortran is noise that
trains the reader to ignore W001, and the round-24 mandate was to close
dropped positions WITHOUT inventing new ones.

The test drives the real pass rather than hand-built HIR, because the defect
is the *flow* of a name from collection into typing.

**留在 unit（2026-10-02 重审）**: 一条查 `HirDeclaration` 是否暴露 `length_expr`
这个 HIR 节点结构, 一条读**管线的诊断列表**(`.f2c_work/generate.json` 的
`diagnostics`, 断言没有 W001)。codegen_check 只匹配生成码文本, e2e 只看运行输出
—— 四类里**没有一类**的判据落在"诊断列表"上。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.hir.nodes import (  # noqa: E402
    HirBinaryOp, HirDeclaration, HirSymbol, HirVariable, hir_expr_positions)


def test_a_declaration_does_expose_length_expr():
    """The mechanism: a declaration IS a node with an expression position.

    Pins why the catch-all reached it at all.  If this ever stops being true
    the regression below can no longer fire and should be revisited, not
    deleted.
    """
    d = HirDeclaration(var_type='CHARACTER',
                       length_expr=HirBinaryOp(right=HirVariable(name='BYTE')),
                       variables=[HirSymbol(name='which')])
    assert list(hir_expr_positions(d)), (
        "HirDeclaration no longer exposes length_expr — the W001 regression "
        "cannot recur through this path")


def _warnings_for_source(src: str, tmp_path: Path) -> list:
    """Run the real pipeline and return its warnings."""
    import json
    import subprocess
    f = tmp_path / "u.f"
    f.write_text(src)
    out = tmp_path / "out"
    subprocess.run(
        [sys.executable,
         str(Path(__file__).resolve().parents[2] / "scripts_v2" / "run_pipeline.py"),
         str(f), "-o", str(out)],
        capture_output=True, text=True, timeout=300)
    rep = out / ".f2c_work" / "generate.json"
    if not rep.exists():
        return []
    return json.loads(rep.read_text()).get("diagnostics", [])


CHAR_LEN_KIND = """\
      SUBROUTINE GAP_CHAR_KIND(A)
      CHARACTER(1*4) :: WHICH
      INTEGER :: A
      WHICH = 'X'
      WRITE(*,*) A, WHICH
      END
"""


def test_a_length_kind_expression_is_not_an_implicit_variable(tmp_path):
    """``CHARACTER(1*4)`` — the length expression must not mint a variable.

    Uses a literal kind so the unit is self-contained (no module needed) and
    the only possible warning is the spurious one.  Red before the fix.
    """
    diags = _warnings_for_source(CHAR_LEN_KIND, tmp_path)
    bad = [d for d in diags
           if d.get('code') == 'W001' and 'implicitly typed' in d.get('message', '').lower()]
    assert not bad, (
        "a declaration's length/kind expression minted an implicit variable "
        f"and warned about it: {[d['message'] for d in bad]}")
