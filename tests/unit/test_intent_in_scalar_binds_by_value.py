"""An INTENT(IN) scalar dummy is bound by value, not by reference.

The ABI passes every scalar dummy as `void*`, and the deref block restores a
typed alias.  When that alias is a REFERENCE the compiler must reload it at
every statement, because a store through another dummy might alias caller
memory — the project builds with `-fno-strict-aliasing`, so it may not assume
otherwise.  Measured on `tests/perf/perf_elem_dummy_update.f`: 81 instructions
with 7 such reloads as a reference against 43 with 2 by value, 0.22s -> 0.11s
(that repro 6.70x -> 1.11x).

Binding by value is safe for an INTENT(IN) dummy by the STANDARD, not by any
scan of the body: Fortran forbids passing an INTENT(IN) actual to a definable
dummy (F2018 15.5.2.4), so nothing the callee reaches can write it.  That is
why this test does not try to enumerate write paths — two earlier attempts
that did (scanning for `&x`/`x.data()`, then also for call arguments) broke
all 485 MYSTRAN decks, and the first of them broke the corpus while the test
covering it passed, because the test's forwarding case lowered to `&x` rather
than the `f2c_arg(x)` the corpus used.  The predicate here is the declared
contract, so there is nothing to get subtly wrong.
"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

SRC = """
subroutine mixed(a, k, m, n)
  real(8), intent(in)    :: a
  integer, intent(in)    :: k
  real(8), intent(inout) :: m
  integer                :: n
  integer :: i
  n = k
  do i = 1, n
    m = m + a * k
  enddo
end subroutine

subroutine forwarded(s, t)
  real(8), intent(in) :: s
  real(8) :: t
  call sink(s)
  t = s
end subroutine

subroutine sink(u)
  real(8) :: u
  u = u + 1.0d0
end subroutine
"""


@pytest.fixture(scope="module")
def generated(tmp_path_factory):
    d = tmp_path_factory.mktemp("intentin")
    (d / "intentin.f90").write_text(SRC)
    out, work = d / "out", d / "work"
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts_v2" / "run_pipeline.py"),
         str(d / "intentin.f90"), "--work-dir", str(work),
         "--output-dir", str(out), "--force", "--fc", "gfortran"],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    cpp = out / "intentin.cpp"
    assert cpp.is_file(), f"no .cpp emitted: {sorted(p.name for p in out.iterdir())}"
    return cpp.read_text()


def _binding(code: str, routine: str, dummy: str) -> str:
    m = re.search(rf"void F2C_ABI_PROC\({routine}\)\s*\((.*?)\)\s*\{{(.*?)\n\}}",
                  code, re.S)
    assert m, f"routine {routine} not found"
    for line in m.group(2).splitlines():
        s = line.strip()
        if re.match(rf"(const )?f2c_[a-z0-9]+&? {dummy} =", s):
            return s
    return ""


def _is_by_value(binding: str) -> bool:
    """`f2c_r8 a = ...` (value) vs `f2c_r8& a = ...` (reference)."""
    lhs = binding.split("=")[0]
    return "&" not in lhs


@pytest.mark.parametrize("routine,dummy", [
    ("mixed", "a"), ("mixed", "k"),
])
def test_intent_in_scalars_bind_by_value(generated, routine, dummy):
    b = _binding(generated, routine, dummy)
    assert b, f"{routine}: no binding for {dummy}"
    assert _is_by_value(b), (
        f"{routine}: {dummy} is INTENT(IN), so no callee can write it and a "
        f"copy is indistinguishable — it should bind by value so the compiler "
        f"can keep it in a register instead of reloading it per statement: {b}")


def test_a_forwarded_intent_in_dummy_still_binds_by_value(generated):
    """Forwarding does not weaken the guarantee.

    `call sink(s)` passes `s` on, but `s` is INTENT(IN), so the callee's dummy
    is not definable either — F2018 15.5.2.4 forbids it.  The first attempt
    at this optimisation copied such a dummy while its guard missed the
    forwarding path, and the callee wrote through a pointer to the copy.
    """
    b = _binding(generated, "forwarded", "s")
    assert b, "forwarded: no binding for s"
    assert _is_by_value(b), (
        f"forwarded: s is INTENT(IN) and stays safe to copy even though it is "
        f"passed on: {b}")


@pytest.mark.parametrize("routine,dummy", [
    ("mixed", "m"),   # INTENT(INOUT) — the caller must see the update
    ("mixed", "n"),   # no INTENT — a definable dummy
])
def test_a_writable_scalar_stays_a_reference(generated, routine, dummy):
    b = _binding(generated, routine, dummy)
    assert b, f"{routine}: no binding for {dummy}"
    assert not _is_by_value(b), (
        f"{routine}: {dummy} may be written (INTENT(INOUT) or no INTENT), so "
        f"copying it would drop the write: {b}")
