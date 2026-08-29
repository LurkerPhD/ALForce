"""Unified counting: benchmark counts, stem-status stats, test-result
summary.  All counting/formatting in scripts_v2 lives here — bench.py /
state.py / runner.py just delegate or call back.

    BenchCounts   — parse benchmark.py output (external contract)
    StemStats     — PASS/BUILD_FAIL/runtime/F2C_FAIL over f2c_state.json
    test_summary  — one-line summary over test.py v2 RunResults
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import state as st
from . import log


# ── benchmark output counts ───────────────────────────────────
@dataclass
class BenchCounts:
    p: int = 0
    diff: int = 0
    timeout: int = 0
    crash: int = 0

    @classmethod
    def parse(cls, output: str) -> 'BenchCounts':
        """Parse benchmark.py output lines into counts.

        Recognized lines: ``CRASHED(...)``, ``TIMEOUT``/``SLOW``,
        ``FAIL <name>``, ``PASS: N``.
        """
        c = cls()
        for line in output.splitlines():
            s = line.strip()
            if s.startswith('CRASHED'):
                c.crash += 1
            elif s.startswith('TIMEOUT') or s.startswith('SLOW'):
                c.timeout += 1
            elif s.startswith('FAIL '):
                c.diff += 1
            elif s.startswith('PASS:'):
                try:
                    c.p = int(s.split()[1])
                except (IndexError, ValueError):
                    pass
        return c

    def is_clean(self) -> bool:
        return self.crash == 0 and self.timeout == 0 and self.diff == 0

    def tag_count(self, status: str) -> int:
        """Count for a stem-status name (PASS→p, BUILD_FAIL/CRASHED→crash, ...)."""
        tag = status.lower()
        if tag == 'pass':
            return self.p
        if tag in ('build_fail', 'crashed'):
            return self.crash
        if tag == 'diff':
            return self.diff
        if tag in ('timeout', 'slow'):
            return self.timeout
        return 0

    def format(self, status: str) -> str:
        """``PASS(n)`` style label for one status; empty when zero."""
        cnt = self.tag_count(status)
        return f"{st.color_status(status)}({cnt})" if cnt \
            else st.color_status(status)


# ── stem-status stats ─────────────────────────────────────────
@dataclass
class StemStats:
    pass_n: int = 0
    build_fail: int = 0
    runtime_fail: int = 0
    f2c_fail: int = 0

    @property
    def total(self) -> int:
        return self.pass_n + self.build_fail + self.runtime_fail + self.f2c_fail

    @classmethod
    def from_status(cls, stem_status: dict[str, str]) -> 'StemStats':
        # Coerce each value to a StemState member (values may be plain
        # strings read off disk) so the identity-based predicates agree.
        states = [st.StemState(v) if isinstance(v, str) else v
                  for v in stem_status.values()]
        return cls(
            pass_n=sum(1 for v in states if v.is_pass()),
            build_fail=sum(1 for v in states
                           if v is st.StemState.BUILD),
            runtime_fail=sum(1 for v in states if v.is_runtime_fail()),
            f2c_fail=sum(1 for v in states
                         if v is st.StemState.F2C_FAIL),
        )

    def line(self) -> str:
        """One-line stats: ``[PASS(p%) | BUILD_FAIL(b%) | runtime(e%) | F2C(f%)] total``."""
        total = self.total
        if not total:
            zero = st.color_status('0(0.0%)')
            return f"[{zero} | {zero} | {zero} | {zero}] 0"

        def _part(n: int) -> str:
            pct = n * 100.0 / total
            return st.color_status(f"{n}({pct:.1f}%)")

        return (f"[{_part(self.pass_n)} | {_part(self.build_fail)} | "
                f"{_part(self.runtime_fail)} | {_part(self.f2c_fail)}] "
                f"{total}")


# ── test-result summary ───────────────────────────────────────
def test_summary(results) -> str:
    """One-line summary over test.py v2 RunResults, by status."""
    from collections import Counter
    c = Counter(r.status for r in results)
    from .runner import (PASS, DIFF, CONVERT_FAIL, CPP_BUILD_FAIL,
                         FORTRAN_BUILD_FAIL, BUILD_FAIL, TIMEOUT, SKIP)
    labels = [
        (PASS, 'PASS', 'green'),
        (DIFF, 'DIFF', 'yellow'),
        (CONVERT_FAIL, 'CONVERT_FAIL', 'red'),
        (CPP_BUILD_FAIL, 'CPP_BUILD_FAIL', 'red'),
        (FORTRAN_BUILD_FAIL, 'FORTRAN_BUILD_FAIL', 'yellow'),
        (BUILD_FAIL, 'BUILD_FAIL', 'red'),
        (TIMEOUT, 'TIMEOUT', 'yellow'),
        (SKIP, 'SKIP', 'yellow'),
    ]
    parts = []
    for status, name, color_name in labels:
        n = c.get(status, 0)
        if n:
            parts.append(f"{log.color(f'{n}', color_name)} {name}")
    prefix = log.color(f"{len(results)} tests: ", 'yellow')
    sep = log.color(', ', 'yellow')
    return prefix + sep.join(parts)
