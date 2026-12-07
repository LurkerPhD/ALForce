"""Interface-block procedure USE recovery (parser).

MYSTRAN ``*_Interface.f90`` files declare a MODULE whose body is a single
INTERFACE block containing one SUBROUTINE per interface.  Those
subroutines ``USE`` the module's real dependencies (e.g. ``USE
BANDIT_MODULE``).  The EDD dependency graph reads USE edges from the
pipeline's parse.json; when the parser skips an abstract-interface
procedure body, every USE inside it is lost — so a producer module
(``BANDIT_MODULE``) could be promoted to C++ while its still-Fortran
Interface consumer still depends on it, and the mixed build then fails
with ``Cannot open module file 'bandit_module.mod'``.

This regression test pins the recovery: the USE statements inside an
INTERFACE block's procedure body must survive parsing.

The fixture below is a MINIMAL REPRODUCTION of that file's shape, not a
paraphrase: ``MODULE`` → ``INTERFACE`` → ``SUBROUTINE`` whose body holds
a run of ``USE <mod>, ONLY : …`` lines followed by a **bare** ``USE
BANDIT_MODULE`` (the line that exposed the bug), then ``IMPLICIT NONE``,
a declaration and a comment-only line before ``END SUBROUTINE``.  The
corpus file (`MYSTRAN/Source/Interfaces/LINK0_Interface.f90`) is not read
here — the file this repository ships is not what the test is about.
"""

import pytest

from alforce.parser.parser import FortranParser
from alforce.lexer.lexer import tokenize

# The corpus's own shape, cut down to what the defect needs.  `USE
# BANDIT_MODULE` sits between two `ONLY` uses, exactly as at
# LINK0_Interface.f90:70 — a bare USE among ONLY-uses is the form that was
# being dropped.
LINK0_SHAPED_SRC = """MODULE LINK0_Interface

   INTERFACE

      SUBROUTINE LINK0

      USE PENTIUM_II_KIND, ONLY       :  BYTE, SHORT, LONG, SINGLE, DOUBLE
      USE IOUNT1, ONLY                :  MOU4, SC1, WRT_BUG
      USE SCONTR, ONLY                :  BLNK_SUB_NAM, BANDIT_ERR, CHKPNT, COMM, DEMO_GRID_LIMIT, ENFORCED, &
                                         EPSIL1_SET, FATAL_ERR, IBIT, KMAT_BW, KMAT_DEN, LGRID, LINKNO, MBUG
      USE NONLINEAR_PARAMS, ONLY      :  LOAD_ISTEP
      USE BANDIT_MODULE
      USE RIGID_BODY_DISP_MATS, ONLY  :  RBGLOBAL_GSET, TR6_CG, TR6_MEFM, TR6_0
      USE OUTPUT4_MATRICES, ONLY      :  NUM_OU4_REQUESTS, OU4_FILE_UNITS

      IMPLICIT NONE

      CHARACTER, PARAMETER            :: CR13 = CHAR(13)   ! carriage return

                                                           ! Array used to tell subr ELDT_PROC_FOR_RESTART which ELDT to calc

      END SUBROUTINE LINK0

   END INTERFACE

   END MODULE LINK0_Interface
"""


def _parse_units(src: str):
    toks = tokenize(src, "t.f90", free_format=True)
    p = FortranParser(toks)
    return p.parse()


def _collect_use_modules(units) -> set[str]:
    """Gather every USE dependency from the whole AST (recursive).

    Covers ``UseStmt`` body statements and the recovered
    ``InterfaceBlock.uses`` set (USE statements inside abstract-interface
    procedure bodies, which the parser now collects).
    """
    found: set[str] = set()

    def walk(node):
        nonlocal found
        if type(node).__name__ == "InterfaceBlock":
            found |= {u.lower() for u in getattr(node, "uses", set())}
        for attr in ("body", "contains"):
            body = getattr(node, attr, None)
            if not body:
                continue
            for item in body:
                if type(item).__name__ == "UseStmt":
                    found.add(getattr(item, "module_name", "").lower())
                walk(item)
        for attr in ("procedures",):
            procs = getattr(node, attr, None)
            if isinstance(procs, list):
                for p_ in procs:
                    if hasattr(p_, "body"):
                        walk(p_)

    for u in units:
        walk(u)
    return found


class TestInterfaceProcUseRecovery:
    def test_use_inside_interface_subroutine_survives(self):
        # The exact shape of MYSTRAN *_Interface.f90: MODULE + INTERFACE
        # block whose SUBROUTINE body holds the USE statements.
        src = """MODULE M
      INTERFACE
         SUBROUTINE S
         USE BANDIT_MODULE
         USE IOUNT1, ONLY : F06
         END SUBROUTINE
      END INTERFACE
      END MODULE M
"""
        units = _parse_units(src)
        uses = _collect_use_modules(units)
        assert "bandit_module" in uses
        assert "iount1" in uses

    def test_the_link0_shaped_module_keeps_its_bare_use(self):
        """`LINK0_Interface.f90` 的完整形状：裸 `USE BANDIT_MODULE` 必须存活。

        这是暴露该 bug 的那一行 —— `LINK0_Interface.f90:70` 是一行**不带
        ONLY** 的 `USE BANDIT_MODULE`，夹在成排的 `USE …, ONLY : …` 之间。
        接口体被跳过时它一起丢了，于是 `BANDIT_MODULE` 可能被提升为 C++，
        而仍在 Fortran 的消费者依赖它 → 混合构建报
        ``Cannot open module file 'bandit_module.mod'``。

        夹具与语料文件逐条同形（含 `&` 续行、`IMPLICIT NONE`、声明行、
        注释行），但**不读取**语料 —— 本测试断言的是解析器的行为。
        """
        uses = _collect_use_modules(_parse_units(LINK0_SHAPED_SRC))
        assert "bandit_module" in uses, (
            "INTERFACE 体内那行裸 `USE BANDIT_MODULE` 没被回收 —— "
            "它就是 LINK0_Interface.f90:70 触发混合构建 "
            "`Cannot open module file 'bandit_module.mod'` 的那一行")
        # Every USE in the body must survive, not merely that one — the
        # recovery is all-or-nothing (the whole procedure body used to be
        # skipped), so a partial recovery would be a different defect.
        for mod in ("pentium_ii_kind", "iount1", "scontr",
                    "nonlinear_params", "rigid_body_disp_mats",
                    "output4_matrices"):
            assert mod in uses, (
                f"`USE {mod.upper()}` 也丢了 —— 整个接口体一起被跳过，"
                "不是只丢裸 USE 那行")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
