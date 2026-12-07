"""Regression test for ENTRY saved-storage matching in multi-unit --fno-automatic batches."""

import sys
from pathlib import Path

from alforce.pipeline import cli_main


def test_entry_saved_local_in_multi_unit_fno_automatic_batch(tmp_path: Path) -> None:
    """An ENTRY unit followed by a plain unit must still bind ENTRY_SHARED storage.

    Regression for ``src/passes/_solve_decls.py`` where the ``fno_auto_scopes``
    loop variable ``unit`` leaked past its loop and was read instead of
    ``decl_unit``, causing ``E_BOUND`` whenever the last unit in a batch had no
    ``ENTRY`` statements under ``--fno-automatic``.
    """
    f1 = tmp_path / "entry_unit.f"
    f2 = tmp_path / "plain_unit.f"
    out = tmp_path / "out"

    f1.write_text(
        "      SUBROUTINE ENT_SUB(A)\n"
        "      REAL A\n"
        "      CHARACTER*8 NAME\n"
        "      NAME = 'OK'\n"
        "      A = 1.0\n"
        "      RETURN\n"
        "      ENTRY ENT_ALT(A)\n"
        "      A = 2.0\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    f2.write_text(
        "      SUBROUTINE PLAIN_SUB(X)\n"
        "      REAL X\n"
        "      X = 3.0\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )

    old_argv = sys.argv
    try:
        sys.argv = [
            "alforce",
            str(f1),
            str(f2),
            "-o",
            str(out),
            "--fno-automatic",
            "-q",
        ]
        rc = cli_main()
    finally:
        sys.argv = old_argv

    assert rc == 0
    assert (out / "entry_unit.cpp").exists()
    assert (out / "plain_unit.cpp").exists()
