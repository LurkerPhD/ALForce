"""ALForce's repo shape: a corpus's acceptance is a PLAN, not a program.

The mechanism that reads a plan, and the templates it fills, live in PDD
(ALCorpora); their behaviour is tested there, beside the code.  What is left
here is the one assertion about THIS repository's layout — that no per-corpus
benchmark program has crept back into ALForce's own skills.

Each corpus had 700~800 lines of Python describing how it is run and judged,
and the harness imported four callables out of them.  All of it is data now.
A per-corpus benchmark program reappearing means the mechanism has an escape
hatch again — and the one it had is what made three programs impossible to
delete: the facts existed only inside them.
"""

from __future__ import annotations

from pathlib import Path


def test_no_per_corpus_benchmark_program_exists():
    repo = Path(__file__).resolve().parents[2]
    found = sorted(
        str(p.relative_to(repo)) for p in repo.glob('.github/skills/*benchmark*'))
    assert not found, (
        'a per-corpus benchmark skill is back; corpus acceptance belongs in '
        f'the corpus\'s plan (build_<corpus>/verification_plan.json): {found}')
    for stray in ('scripts_v2/edd/bench_hooks.py',):
        assert not (repo / stray).exists(), stray
