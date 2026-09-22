"""One mechanism runs a plan it has never seen.

The three corpora's acceptance is 700~800 lines of Python each, and the
harness asks each of them four questions through imported callables.  This is
the runner that replaces all of that: it reads a plan, discovers the cases,
runs them, renders the verdicts, and decides.

The fixture here is a corpus that does not exist — a shell script asked to
write a file, golden copies of what the reference wrote, and a plan.  That is
the point: if the runner works for a corpus invented in a tmpdir, it is
working from the plan rather than from knowledge of a corpus.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from scripts_v2.edd import bench_suite
from scripts_v2.edd.compare import lockstep
from src.verification_plan import Golden, Run, Target, VerificationPlan

# ── a corpus invented in a tmpdir ─────────────────────────────

#: Reads its input file, answers.  ``FAIL`` in the input makes it write a
#: value that disagrees with the golden; ``CRASH`` makes it exit 139, which
#: a shell reports as a signal; ``HANG`` makes it outlive the budget.
_TARGET = """\
#!/bin/sh
set -e
in="$1"
out="$2"
case "$(cat "$in")" in
  *CRASH*) exit 139 ;;
  *HANG*)  sleep 30; echo "slow 1.0" > "$out" ;;
  *BAD*)   printf 'VALUE 9.0\\n' > "$out" ;;
  *)       printf 'VALUE 1.0\\n' > "$out" ;;
esac
"""


def _corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A tree with three cases, a runner, and the reference's own output."""
    tree, origin = tmp_path / 'build', tmp_path / 'origin'
    (tree / 'bin').mkdir(parents=True)
    (origin / 'cases').mkdir(parents=True)
    runner = tree / 'bin' / 'runner'
    runner.write_text(_TARGET)
    runner.chmod(0o755)

    cases = tmp_path / 'cases'
    cases.mkdir(parents=True)
    for name, body in (('a', 'GOOD'), ('b', 'GOOD'), ('c', 'GOOD')):
        (cases / f'{name}.in').write_text(body + '\n')
        (origin / 'cases' / f'{name}.in.out').write_text('VALUE 1.0\n')
    return tree, origin, cases


def _plan(tree: Path, cases_dir: Path, **over) -> VerificationPlan:
    kw = dict(
        plan_version=1,
        target=Target(kind='product', product='runner'),
        cases={'kind': 'one_per_dir', 'root': str(cases_dir),
               'input': {'name': '{id}.in'}, 'id': {'from': 'stem'}},
        inputs={'from': 'input_only'},
        staging=(),
        run=Run(kind='process', argv=('{target}', '{input.name}', '{out}'),
                cwd='{work}', exit_accept=(0,), case_timeout_s=5),
        produced=({'name': '{input.stem}.out', 'as': 'out'},),
        golden=Golden(source='reference_run', root='{origin}',
                      path='cases/{input.stem}.in.out'),
        assertions=({'kind': 'artifact', 'path': '{out}', 'exists': True},
                    {'kind': 'text_lockstep', 'produced': '{out}',
                     'reference': '{golden}', 'drop': [], 'rtol': 0.05,
                     'atol': 0.5}),
        report={'repeats': 1},
        summary={'require_zero': ('diff', 'crash', 'timeout'),
                 'require_min': {'pass': 1}},
    )
    kw.update(over)
    return VerificationPlan(**kw)


def _env(tmp_path: Path, tree: Path, origin: Path, cases: Path):
    return bench_suite.Env(target=tree / 'bin' / 'runner', tree=tree,
                           origin=origin, results=tmp_path / 'results',
                           jobs=1, cases_root=cases)


# ── discovery ─────────────────────────────────────────────────

def test_the_cases_are_discovered_from_the_plans_own_declaration(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    found = bench_suite.discover(_plan(tree, cases), _env(tmp_path, tree,
                                                          origin, cases))

    assert [c.id for c in found] == ['a', 'b', 'c']
    assert all(c.input.is_file() for c in found)


# ── the happy path ────────────────────────────────────────────

def test_a_clean_run_passes_and_says_so(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    res = bench_suite.run(_plan(tree, cases), _env(tmp_path, tree, origin, cases))

    assert res.ok
    assert res.counts.p == 3
    assert res.counts.diff == 0
    assert 'PASS: 3, FAIL: 0, TOTAL: 3' in res.output
    assert 'Benchmark Total CPU time:' in res.output


def test_the_counts_line_is_never_colour_wrapped(tmp_path):
    """The defect that made MYSTRAN report 0 passing cases for so long.

    The line the harness reads is machine-readable, so the printer does not
    put terminal colour on it.  Colour belongs on the human heading.
    """
    tree, origin, cases = _corpus(tmp_path)
    res = bench_suite.run(_plan(tree, cases), _env(tmp_path, tree, origin, cases))

    for line in res.output.splitlines():
        if line.strip().startswith('PASS:'):
            assert '\x1b[' not in line


# ── each failure kind is observed, not inferred ───────────────

def test_a_value_difference_is_a_diff_with_both_lines(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'b.in').write_text('BAD\n')

    res = bench_suite.run(_plan(tree, cases), _env(tmp_path, tree, origin, cases))

    assert not res.ok
    bad = [r for r in res.results if r.id == 'b'][0]
    assert bad.verdict == 'diff'
    assert bad.diffs == [(0, 'VALUE 9.0', 'VALUE 1.0')]
    assert 'FAIL b' in res.output


def test_a_signal_is_a_crash_not_a_diff(tmp_path):
    """Exit 139 from a shell is death by signal, and the plan's accepted set
    (``(0,)``) does not include it — but the verdict says WHICH."""
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'b.in').write_text('CRASH\n')

    res = bench_suite.run(_plan(tree, cases), _env(tmp_path, tree, origin, cases))

    bad = [r for r in res.results if r.id == 'b'][0]
    assert bad.verdict == 'crashed'
    assert 'CRASHED b' in res.output
    assert res.counts.crash == 1


def test_an_unlisted_exit_code_is_a_crash_even_without_a_signal(tmp_path):
    """The accepted set is the corpus's, and outside it is a failure."""
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'b.in').write_text('GOOD\n')
    plan = _plan(tree, cases, run=Run(
        kind='process', argv=('sh', '-c', 'exit 7'), cwd='{work}',
        exit_accept=(0,), case_timeout_s=5))

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert [r.verdict for r in res.results] == ['crashed'] * 3
    assert res.counts.crash == 3


def test_a_case_that_outlives_its_budget_is_a_timeout(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'b.in').write_text('HANG\n')
    plan = _plan(tree, cases, run=Run(
        kind='process', argv=('{target}', '{input.name}', '{out}'),
        cwd='{work}', exit_accept=(0,), case_timeout_s=1))

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert [r.verdict for r in res.results if r.id == 'b'] == ['timeout']
    assert res.counts.timeout == 1
    assert not res.ok


def test_an_input_that_is_not_staged_cannot_produce_a_false_pass(tmp_path):
    """The failure mode this runner had in its own first version.

    The case runs with ``cwd={work}`` and is handed a bare input NAME, so an
    input that was never copied into the work dir is not there.  A program
    that then falls through to a default branch reports a clean PASS for a
    run that read nothing — measured: with ``inputs`` ignored, all three
    fixture cases passed and the ``BAD`` one that must diff reported pass.

    So staging is not a convenience; it is what makes the verdict mean
    anything.  The plan declares it, and this pins that ignoring the
    declaration is visible.
    """
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'b.in').write_text('BAD\n')
    # A plan that declares NO staging at all.
    plan = _plan(tree, cases, inputs={})

    # `problems()` refuses it, so `run` never starts: the plan is rejected
    # rather than executed into a meaningless green.
    with pytest.raises(bench_suite.PlanRunError, match='inputs.from'):
        bench_suite.run(plan, _env(tmp_path, tree, origin, cases))


# ── the plan's own requirements decide, not a convention ──────

def test_a_run_that_reported_nothing_is_not_ok(tmp_path):
    """``require_min`` is what stops a vacuous green.

    Every case passes, and the plan still fails, because the plan says it
    requires at least one case to have RUN and this run saw none — which is
    the state two of the three real corpora were silently in.
    """
    tree, origin, cases = _corpus(tmp_path)
    empty = tmp_path / 'empty'
    empty.mkdir()
    env = bench_suite.Env(target=tree / 'bin' / 'runner', tree=tree,
                          origin=origin, results=tmp_path / 'results',
                          jobs=1, cases_root=empty)

    res = bench_suite.run(_plan(tree, cases), env)

    assert res.results == []
    assert not res.ok


def test_a_plan_requiring_zero_diffs_fails_on_one(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    (cases / 'c.in').write_text('BAD\n')

    res = bench_suite.run(_plan(tree, cases), _env(tmp_path, tree, origin, cases))

    assert not res.ok
    assert res.counts.diff == 1


def test_a_declared_minimum_that_is_not_met_fails(tmp_path):
    """``require_min`` is a floor, not a formality."""
    tree, origin, cases = _corpus(tmp_path)
    plan = _plan(tree, cases,
                 summary={'require_zero': (), 'require_min': {'pass': 4}})

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert res.counts.p == 3
    assert not res.ok


# ── the origin: the same plan, the reference instance ─────────

def test_the_reference_run_captures_what_the_plan_calls_golden(tmp_path):
    """``origin`` = run the reference through THIS plan and keep its output.

    One rule for every corpus, and it is why the reference and the candidate
    traverse the same code path.
    """
    tree, origin, cases = _corpus(tmp_path)
    for f in (origin / 'cases').glob('*.out'):
        f.unlink()                      # no golden yet

    plan = _plan(tree, cases)
    n = bench_suite.ensure_reference(plan, _env(tmp_path, tree, origin, cases))

    assert n == 3
    assert (origin / 'cases' / 'a.in.out').read_text() == 'VALUE 1.0\n'


def test_a_reference_run_that_fails_captures_NOTHING(tmp_path):
    """A failed reference must not become the thing every later run is judged by.

    This is the LAPACK hook's old guard ("returning a count for a failed run
    would hand the loop an origin that misjudges every later batch") stated
    once, for every corpus, instead of remembered by each hook.
    """
    tree, origin, cases = _corpus(tmp_path)
    for f in (origin / 'cases').glob('*.out'):
        f.unlink()
    (cases / 'a.in').write_text('BAD\n')

    plan = _plan(tree, cases,
                 assertions=({'kind': 'artifact', 'path': '{out}',
                              'exists': True},),
                 summary={'require_zero': ('diff',), 'require_min': {'pass': 1}})
    # No golden files exist, so nothing is compared; force a failure through
    # the accepted exit codes instead.
    plan = _plan(tree, cases, run=Run(
        kind='process', argv=('sh', '-c', 'exit 3'), cwd='{work}',
        exit_accept=(0,), case_timeout_s=5))

    n = bench_suite.ensure_reference(plan, _env(tmp_path, tree, origin, cases))

    assert n == 0
    assert not list((origin / 'cases').glob('*.out'))


def test_the_origin_is_ready_only_when_COMPLETE(tmp_path):
    """A partial origin used to count as ready — ``any(rglob('*.out'))``.

    Measured consequence: a killed reference run left 1 of 3 goldens, the
    origin reported ready, and the two cases without a golden were scored
    "runtime-only PASS" — a whole corpus silently green.
    """
    tree, origin, cases = _corpus(tmp_path)
    env = _env(tmp_path, tree, origin, cases)
    plan = _plan(tree, cases)

    assert bench_suite.origin_ready(plan, env)
    (origin / 'cases' / 'b.in.out').unlink()

    assert not bench_suite.origin_ready(plan, env)


def test_a_self_verifying_plan_is_ready_on_its_STAMP(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    env = _env(tmp_path, tree, origin, cases)
    plan = _plan(tree, cases,
                 golden=Golden(source='none', root='{origin}', path='',
                               stamp='self_verifying.origin'))

    assert not bench_suite.origin_ready(plan, env)
    (origin / 'self_verifying.origin').write_text('clean reference run\n')
    assert bench_suite.origin_ready(plan, env)


# ── the runner invents nothing ────────────────────────────────

def _code_strings(path: Path) -> list[str]:
    """Every string constant that is not a docstring.

    The same method the harness's own guard uses
    (``scripts_v2/tests/test_config_bench.py``): a module's prose is allowed
    to name a corpus while explaining itself; its CODE is not.
    """
    import ast
    tree = ast.parse(path.read_text())
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.ClassDef,
                             ast.AsyncFunctionDef)):
            body = getattr(node, 'body', [])
            if body and isinstance(body[0], ast.Expr) and \
                    isinstance(body[0].value, ast.Constant) and \
                    isinstance(body[0].value.value, str):
                docs.add(id(body[0].value))
    return [n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docs]


def test_the_runner_carries_no_corpus_name():
    """Same guard the harness has: the mechanism must not know a corpus."""
    import re
    offenders = [s for s in _code_strings(Path(bench_suite.__file__))
                 if re.search(r'nastran|mystran|lapack', s, re.IGNORECASE)]

    assert not offenders, f'the runner names a corpus: {offenders}'


def test_the_plan_survives_being_written_and_reread(tmp_path):
    """A run is reproducible from the committed file, not from memory."""
    tree, origin, cases = _corpus(tmp_path)
    plan = _plan(tree, cases)
    p = tmp_path / 'verification_demo.json'
    plan.save(p)

    again = VerificationPlan.load(p)
    res = bench_suite.run(again, _env(tmp_path, tree, origin, cases))

    assert res.ok
    assert json.loads(p.read_text())['plan_version'] == 1


def test_the_runner_does_not_mutate_the_plan(tmp_path):
    tree, origin, cases = _corpus(tmp_path)
    plan = _plan(tree, cases)
    before = json.dumps(plan.to_json(), sort_keys=True)

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert json.dumps(plan.to_json(), sort_keys=True) == before


def test_lockstep_is_the_assertion_the_runner_uses(tmp_path):
    """Not a second comparator: the one in compare.py, called with the
    plan's declared drop list and tolerance."""
    tree, origin, cases = _corpus(tmp_path)
    plan = _plan(tree, cases)

    assert lockstep('VALUE 1.0\n', 'VALUE 1.0\n', drop=plan.assertions[1]['drop'],
                    rtol=plan.assertions[1]['rtol'],
                    atol=plan.assertions[1]['atol']) == []
