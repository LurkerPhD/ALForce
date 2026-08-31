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
"""

import pytest

from src.parser.parser import FortranParser
from src.lexer.lexer import tokenize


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

    def test_real_link0_interface(self):
        # The real file that exposed the bug: LINK0_Interface.f90 USEs
        # BANDIT_MODULE inside its INTERFACE procedure body.
        import os
        path = os.path.join(
            os.path.dirname(__file__),
            "..", "..", "benchmarks", "MYSTRAN", "Source",
            "Interfaces", "LINK0_Interface.f90",
        )
        if not os.path.exists(path):
            pytest.skip("MYSTRAN source not present")
        src = open(path).read()
        units = _parse_units(src)
        uses = _collect_use_modules(units)
        assert "bandit_module" in uses
