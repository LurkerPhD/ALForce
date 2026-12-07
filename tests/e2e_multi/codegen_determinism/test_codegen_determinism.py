"""Generated-code determinism — the blind spot the normal gates cannot see.

Why this file exists.  While annotating this tree for mypy, a *type-only* edit
replaced an implicit-variable dict with ``set(...keys())`` at a call into
``build_implicit_decls``.  That callee ITERATES the names it is given and
declares them in that order, so the change made the generated body depend on
Python's per-process string-hash order: every generated ``.cpp`` with more than
one implicit name varied run to run.

No ordinary gate catches that:

  * ``pytest tests/unit`` — each run passes; the output is simply different
    each time, and nothing is comparing two runs.
  * end-to-end diff vs golden — also passes whenever both sides of *that*
    comparison happen to draw the same order.
  * mypy / ruff / bandit — a ``set`` is a perfectly valid ``set``.

It took a repeat-conversion md5 check to find it, which is what these tests
encode.  ``set`` is the natural thing to reach for when a checker demands a
``set``; this test is the reason that reach now fails loudly instead.

The second test is the complementary end-to-end guard: a *crash* introduced by
an annotation is invisible to the same three gates (mypy accepts a name that
exists only under ``if TYPE_CHECKING:`` — it evaluates the flag as True), so one
representative conversion is run for real.


**留 unit（2026-10-02 重审）**: 判据是**跨运行逐字节同一性**(同输入、不同 PYTHONHASHSEED 转译, md5 必须相同)。四个类里**没有一个**做跨运行字节比对 —— 4 配置是 4 次独立转译, 但 codegen_check 的比对是**逐配置的文本 pattern 匹配**(`pat in text`), 两个配置因 hash 顺序产出不同字节时**两边都过**。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]

from tests.unit.deck_path import deck_path  # noqa: E402  (after REPO)

# Decks chosen for what they exercise in the implicit-variable path: several
# unnamed locals (the ordering-sensitive case), ENTRY + EQUIVALENCE, a COMMON
# block, and an implied-DO array constructor.  Each is a plain e2e_single deck,
# so the list cannot drift away from the corpus that the gate already runs.
#
# NOT just one representative deck.  CI's determinism check
# (scripts_v2/util/check_determinism.py) runs a single deck — 2int.f — and a
# deliberate injection of the very bug this guards against (an unordered
# __iter__ over the implicit names) still reported
# "PASS: output identical across seeds" on it: that deck does not exercise the
# ordering-sensitive path.  gap_entry_equiv_real_label_3.f and
# call_grids3_para.f both DO catch it, which is why they lead the list.
DECKS = [
    "gap_entry_equiv_real_label_3.f",   # the deck the set() regression broke
    "call_grids3_para.f",               # second independent catcher
    "2int.f",
    "hollerith.f",
    "data_implied_do.f",
]

# The seeds CI pins.  Setting PYTHONHASHSEED explicitly makes the check
# DETERMINISTIC rather than probabilistic: relying on each fresh interpreter's
# random seed can pass by luck when two runs happen to draw the same order.
SEEDS = ("0", "1", "2")


def _convert(deck: str, out: Path, seed: str) -> str:
    """Convert *deck* under hash *seed* in a FRESH interpreter; return the text.

    A subprocess rather than an in-process call is the point: PYTHONHASHSEED is
    read once at interpreter start, so an in-process re-run would keep the same
    hash order and agree with itself even with the bug present.
    """
    out.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "alforce.pipeline",
        "--single", str(deck_path(deck)),
        "--work-dir", str(out / "w"),
        "--output-dir", str(out / "o"),
        "-q",
    ]
    env = os.environ.copy()
    src_dir = str(REPO / "src")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = (
        f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else src_dir
    )
    env["PYTHONHASHSEED"] = seed
    proc = subprocess.run(cmd, cwd=REPO, env=env, capture_output=True,
                          text=True, timeout=600)
    assert proc.returncode == 0, (
        f"conversion of {deck} failed (rc={proc.returncode})\n"
        f"stdout:\n{proc.stdout[-3000:]}\nstderr:\n{proc.stderr[-2000:]}"
    )
    cpps = sorted((out / "o").glob("*.cpp"))
    assert cpps, f"no .cpp produced for {deck}\n{proc.stdout[-2000:]}"
    return "\n".join(p.read_text() for p in cpps)


@pytest.mark.parametrize("deck", DECKS)
def test_conversion_is_byte_identical_across_hash_seeds(deck, tmp_path):
    """Conversion of one deck must be byte-identical under different hash seeds.

    Catches iteration over an unordered container where that order reaches the
    generated code.
    """
    runs = [_convert(deck, tmp_path / f"s{s}", s) for s in SEEDS]
    assert runs[0] == runs[1] == runs[2], (
        f"{deck}: generated C++ differs across PYTHONHASHSEED={SEEDS}. "
        f"Something in the lowering path iterates an unordered container "
        f"(typically a set) and that order lands in the output. "
        f"lengths={[len(r) for r in runs]}"
    )


def test_conversion_produces_output_at_all(tmp_path):
    """A trivial-but-representative deck must convert with zero errors.

    Guards the failure class that mypy AND pytest both miss: a name imported
    only under ``if TYPE_CHECKING:`` used at runtime raises NameError, killing
    every conversion while all 1066 unit tests stay green (this happened).
    """
    text = _convert("2int.f", tmp_path / "smoke", "0")
    assert "MAIN__" in text or "extern \"C\"" in text, (
        "conversion produced no recognizable translation unit"
    )
