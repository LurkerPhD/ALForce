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
from pathlib import Path

import pytest

from alcorpora.verify import suite as bench_suite
from alcorpora.verify.compare import lockstep
from alcorpora.verification_plan import Golden, Run, Target, VerificationPlan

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


def _dirs_corpus(tmp_path: Path) -> tuple[Path, Path, Path]:
    """The REAL one-per-directory shape.

    A directory per case, holding an input whose name is the corpus's own
    normalisation of the directory's (NASTRAN: ``D01-00-0A`` holding
    ``d01000a.inp``), plus a directory that is NOT a case and must not be
    discovered as one (``Archive``).
    """
    tree = tmp_path / 'build'
    (tree / 'bin').mkdir(parents=True)
    runner = tree / 'bin' / 'runner'
    runner.write_text(_TARGET)
    runner.chmod(0o755)
    cases = tmp_path / 'verification'
    origin = tmp_path / 'origin'
    (origin / 'cases').mkdir(parents=True)
    for name, body in (('D01-00-0A', 'GOOD'), ('D02-01-1A', 'GOOD')):
        d = cases / name
        d.mkdir(parents=True)
        (d / f'{name.lower().replace("-", "")}.inp').write_text(body + '\n')
        (origin / 'cases' / f'{name}.out').write_text('VALUE 1.0\n')
    # …and a directory that is a case in nobody's sense.
    (cases / 'Archive').mkdir(parents=True)
    (cases / 'Archive' / 'inp').write_text('not a case\n')
    return tree, origin, cases


#: NASTRAN's own rule, spelled as data: the input is the case id lowercased
#: with its dashes removed, plus the extension.
_INPUT = {'name': '{stem}.inp', 'id_spelling': {'lower': True, 'remove': '-'}}


def _dirs_plan(tree: Path, cases_dir: Path, **over) -> VerificationPlan:
    kw = dict(
        cases={'kind': 'one_per_dir', 'root': str(cases_dir),
               'exclude': ['Archive'],
               'id': {'from': 'dirname'}, 'input': dict(_INPUT),
               'skip_without_input': True},
        produced=({'name': '{input.stem}.out', 'as': 'out'},),
        golden=Golden(source='reference_run', root='{origin}',
                      path='cases/{case_id}.out'),
    )
    kw.update(over)
    return _plan(tree, cases_dir, **kw)


def test_the_input_name_is_the_id_in_the_CORPUS_spelling(tmp_path):
    """A case directory whose input is not named after it verbatim.

    NASTRAN's real shape: the directory is ``D01-00-0A`` and the input inside
    it is ``d01000a.inp`` — the corpus's own normalisation.  The first
    captured plan said ``{id}.inp``, which looks for a file that does not
    exist, so the corpus's whole suite discovered zero cases.
    """
    tree, origin, cases = _dirs_corpus(tmp_path)
    plan = _dirs_plan(tree, cases)

    found = bench_suite.discover(plan, _env(tmp_path, tree, origin, cases))

    assert [c.id for c in found] == ['D01-00-0A', 'D02-01-1A']
    assert found[0].input.name == 'd01000a.inp'
    assert all(c.input.is_file() for c in found)
    # The generic `{stem}` binding is the SAME normalisation, so a plan can
    # name the artifact after the same stem the corpus did.
    assert plan.produced[0]['name'] == '{input.stem}.out'


def test_a_directory_that_is_not_a_case_is_NOT_discovered(tmp_path):
    """``Archive`` holds inputs and is not a case; discovering it would add a
    case the corpus never declared, and it would then have no golden."""
    tree, origin, cases = _dirs_corpus(tmp_path)
    plan = _dirs_plan(tree, cases)

    ids = [c.id for c in bench_suite.discover(
        plan, _env(tmp_path, tree, origin, cases))]

    assert 'Archive' not in ids


def test_a_case_without_its_declared_input_is_SKIPPED_when_the_plan_says_so(
        tmp_path):
    """The corpus's own rule: a directory whose input is missing is not a
    case.  Measured on NASTRAN: 132 of 133 directories have their input.

    Declared, not assumed — a corpus that wants the gap to show up instead
    leaves this off, and `require_min` makes it visible.
    """
    tree, origin, cases = _dirs_corpus(tmp_path)
    (cases / 'D02-01-1A' / 'd02011a.inp').unlink()
    plan = _dirs_plan(tree, cases)

    assert [c.id for c in bench_suite.discover(
        plan, _env(tmp_path, tree, origin, cases))] == ['D01-00-0A']


def test_a_missing_input_is_a_GAP_when_the_plan_does_not_skip(tmp_path):
    tree, origin, cases = _dirs_corpus(tmp_path)
    (cases / 'D02-01-1A' / 'd02011a.inp').unlink()
    # No `skip_without_input`: the gap is kept, and `require_min` shows it.
    plan = _dirs_plan(tree, cases, cases={
        'kind': 'one_per_dir', 'root': str(cases), 'exclude': ['Archive'],
        'id': {'from': 'dirname'}, 'input': dict(_INPUT)})

    found = bench_suite.discover(plan, _env(tmp_path, tree, origin, cases))

    assert len(found) == 2
    assert sum(1 for c in found if not c.input.is_file()) == 1


def test_a_real_case_per_directory_run_passes(tmp_path):
    """End to end on the shape: staged whole, compared against the golden."""
    tree, origin, cases = _dirs_corpus(tmp_path)
    plan = _dirs_plan(tree, cases, inputs={'from': 'case_dir'})

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert res.ok
    assert res.counts.p == 2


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


def test_a_restart_chain_member_captures_its_own_golden(tmp_path):
    """A chain member's output IS its golden, wherever the chain ran it.

    A chained case runs in ONE directory, named for the FINAL case
    (``work/chain_<id>/``), together with its prerequisites — that is the
    corpus's own semantics (NASTRAN's SOF subsystem needs the interconnected
    database files in one directory, and the state is handed over under the
    next case's name).

    The capture used to re-`discover()` its cases.  `produced` is bound when
    a case RUNS — and for a chain member it is bound to the chain's work dir
    — so a re-discovered case carried an EMPTY `produced`, every chain member
    was skipped, and the case was then judged "no golden".  Measured on
    NASTRAN: 19 of 132, exactly the case ids the plan's `chains.order` names.
    """
    tree, origin, cases = _corpus(tmp_path)
    for f in (origin / 'cases').glob('*.out'):
        f.unlink()

    plan = _plan(tree, cases,
                 produced=({'name': '{work}/{input.stem}.out', 'as': 'out'},
                           {'name': '{work}/{input.stem}.sof1', 'as': 'sof1'}),
                 chains={'order': {'b': ['a']}, 'carry': {'as': 'sof1'}})

    n = bench_suite.ensure_reference(plan, _env(tmp_path, tree, origin, cases))

    assert n == 3, (
        'every case ran, so every case must have a golden — the chain member '
        'included')
    assert (origin / 'cases' / 'b.in.out').is_file(), (
        "the chain member's golden was not captured: it ran, but the capture "
        'looked where a re-discovered case would have been instead of where '
        'the chain actually put it')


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


# ── the corpus's declared preparation ─────────────────────────

#: A program that reports what its environment and its cwd gave it.
_PROBE_TARGET = """\
#!/bin/sh
printf 'FROM_ENV=%s\\n' "$MYVAR" > "$2"
printf 'CONFIG=%s\\n' "$(cat nastran.nml 2>/dev/null)" >> "$2"
"""


def _staging_corpus(tmp_path: Path):
    tree, origin, cases = _corpus(tmp_path)
    # The plan's target is `_env`'s, so the PROBE replaces the fixture's
    # runner rather than sitting beside it.
    runner = tree / 'bin' / 'runner'
    runner.write_text(_PROBE_TARGET)
    runner.chmod(0o755)
    (tmp_path / 'shipped.nml').write_text("name = 'x'\ndircty = 'scratch'\n")
    (tmp_path / 'shipped_dmap').mkdir()
    return tree, origin, cases


def _staging_plan(tree: Path, cases_dir: Path, staging, **over):
    """A plan whose only criterion is that the case RAN.

    The staging tests assert on side effects (an env var seen, a file
    written), so the golden comparison is left out — it would fail first and
    hide what is being pinned.
    """
    return _plan(tree, cases_dir, staging=staging,
                 assertions=({'kind': 'artifact', 'path': '{out}',
                              'exists': True},),
                 run=Run(kind='process',
                         argv=('{target}', '{input.name}', '{out}'),
                         cwd='{work}', exit_accept=(0,), case_timeout_s=5),
                 **over)


def test_the_declared_environment_reaches_the_process(tmp_path):
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'env', 'name': 'MYVAR', 'value': 'hello-{case_id}'},))

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    got = (tmp_path / 'results' / 'a.out').read_text()
    assert 'FROM_ENV=hello-a' in got


def test_a_declared_directory_is_created(tmp_path):
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'mkdir', 'path': '{home}/{case_id}/scratch'},))

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert (tree / '_home' / 'a' / 'scratch').is_dir()


def test_a_declared_symlink_points_at_what_the_corpus_ships(tmp_path):
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'symlink', 'link': '{home}/dmap',
         'target': str(tmp_path / 'shipped_dmap')},))

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    link = tree / '_home' / 'dmap'
    assert link.is_symlink()


def test_home_is_a_short_root_not_the_results_dir(tmp_path):
    """`{home}` must be `{tree}/_home`, never `{results}/_home`.

    It is handed to the corpus as an ABSOLUTE path, and the corpus stores it
    in a fixed-length buffer.  Measured on NASTRAN: `rfdir` (character*80) is
    `home // '/' // 'dmap/rf'`, and the longest scratch path is
    `home/<chain_case_id>/scratch`.  Building `home` under
    `results` (which itself ends in `benchmark_results`) overflowed both by
    one character, so the REFERENCE build could not open its own scratch and
    every golden it captured was the RFOPEN failure instead of the run's
    output.  `{tree}` sits one level up and leaves room.
    """
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'mkdir', 'path': '{home}/{case_id}/scratch'},))

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert not (tmp_path / 'results' / '_home').exists(), (
        '`{home}` moved back under `{results}` — that is the path length '
        'that overflowed NASTRAN\'s character*80 rfdir and corrupted every '
        'captured golden.')


def test_home_leaves_room_for_the_corpus_fixed_length_buffers():
    """The numeric form of the rule above, checked without running anything.

    `character*80` is the corpus's constraint, not ours, so the budget is:
    `len(home) + len('/' + 'dmap/rf')` and
    `len(home) + len('/' + id + '/scratch')` must both stay within 80 for the
    longest id the corpus declares.  NASTRAN's longest is `chain_D02-02-5A`.

    The home measured here is THIS checkout's (`<repo>/build_nastran/
    origin_release/_home`), derived from `__file__` rather than spelled out,
    so it is a canary for the repo growing into the budget -- the failure it
    prevents is a 33-minute gate run discovering it instead.
    """
    longest_id = 'chain_D02-02-5A'
    repo = Path(__file__).resolve().parents[2]
    rel_home = '/build_nastran/origin_release/_home'
    home = str(repo / 'build_nastran' / 'origin_release' / '_home')
    nastran_present = (repo / 'benchmark' / '012-NASTRAN-95').is_dir()

    for suffix in ('/dmap/rf', f'/{longest_id}/scratch'):
        assert len(rel_home) + len(suffix) <= 59, (
            f'`<repo>{rel_home}{suffix}` grew too deep for a character*80 '
            f'buffer ({len(rel_home) + len(suffix)} chars inside repo).')
        if nastran_present:
            assert len(home) + len(suffix) <= 80, (
                f'`{{home}}{suffix}` is {len(home) + len(suffix)} characters and '
                f'must fit a character*80 buffer.  `{{home}}` is '
                f'`{{tree}}/_home`; the tree has grown too deep.')


def test_a_substitution_writes_the_copy_into_the_case_work_dir(tmp_path):
    """A corpus ships a config whose scratch path must be redirected.

    Measured on NASTRAN: without the redirect the program writes its scratch
    outside the per-run home, and without the CAPTURE at all it exits 0 and
    produces NOTHING — 132 cases reporting "no output", which reads as a
    broken transpiler and is a missing preparation.
    """
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'substitute', 'from': str(tmp_path / 'shipped.nml'),
         'to': '{work}/nastran.nml', 'required': True,
         'replace': [["dircty = 'scratch'", "dircty = '{case_id}/scratch'"]]},))

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert res.ok
    got = (tmp_path / 'results' / 'a.out').read_text()
    assert "dircty = 'a/scratch'" in got
    # The shipped file itself is untouched.
    assert (tmp_path / 'shipped.nml').read_text() == \
        "name = 'x'\ndircty = 'scratch'\n"


def test_a_required_substitution_that_NO_LONGER_MATCHES_is_a_hard_error(tmp_path):
    """Its search text is a literal against a file the corpus ships.

    A corpus that renames or reflows that file must fail loudly rather than
    proceed with a config that no longer says what it said — the file is
    shipped, so the mismatch is silent by nature.
    """
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=(
        {'op': 'substitute', 'from': str(tmp_path / 'shipped.nml'),
         'to': '{work}/nastran.nml', 'required': True,
         'replace': [['a line that is not there', 'x']]},))

    with pytest.raises(bench_suite.PlanRunError, match='not in it'):
        bench_suite.run(plan, _env(tmp_path, tree, origin, cases))


#: A program that opens a file by a spelling the corpus ships in a different
#: case.  NASTRAN's restart needs exactly this: it ships ``rscards`` and opens
#: ``RSCARDS``.
_CASE_TARGET = """\
#!/bin/sh
out="$2"
if [ -r RSCARDS ]; then printf 'READ %s\\n' "$(cat RSCARDS)" > "$out"
else printf 'MISSING\\n' > "$out"; fi
"""


#: The alias tests stage the whole case directory, which is where a corpus's
#: supporting decks live — the input alone would never carry ``rscards``.
def _alias_plan(tree: Path, cases_dir: Path, staging, **over):
    return _staging_plan(tree, cases_dir, staging,
                         inputs={'from': 'case_dir'}, **over)


def _alias_corpus(tmp_path: Path):
    tree, origin, cases = _corpus(tmp_path)
    runner = tree / 'bin' / 'runner'
    runner.write_text(_CASE_TARGET)
    runner.chmod(0o755)
    (cases / 'rscards').write_text('CARDS\n')
    (origin / 'cases' / 'a.in.out').write_text('READ CARDS\n')
    return tree, origin, cases


def test_a_staged_file_is_also_reachable_under_its_uppercase_name(tmp_path):
    """Some of a corpus's files are opened case-INsensitively.

    Measured on NASTRAN: it ships ``rscards`` and opens ``RSCARDS``; without
    the second spelling the restart silently reads no cards and reports no
    error of its own — the reference build needs the alias too, which is why
    a golden captured by the older harness has nothing to compare against.
    """
    tree, origin, cases = _alias_corpus(tmp_path)
    plan = _alias_plan(tree, cases, staging=(
        {'op': 'alias', 'in': '{work}'},))

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert res.ok
    assert (tmp_path / 'results' / 'a.out').read_text() == 'READ CARDS\n'


def test_an_alias_never_replaces_a_file_that_is_already_there(tmp_path):
    """A corpus that ships both spellings means them as two files."""
    tree, origin, cases = _alias_corpus(tmp_path)
    (cases / 'RSCARDS').write_text('REAL\n')
    plan = _alias_plan(tree, cases, staging=(
        {'op': 'alias', 'in': '{work}'},))

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    got = (tmp_path / 'results' / 'work' / 'a' / 'RSCARDS')
    assert not got.is_symlink()
    assert got.read_text() == 'REAL\n'


def test_an_operation_the_mechanism_does_not_perform_is_refused(tmp_path):
    tree, origin, cases = _staging_corpus(tmp_path)
    plan = _staging_plan(tree, cases, staging=({'op': 'reboot'},))

    with pytest.raises(bench_suite.PlanRunError, match='reboot'):
        bench_suite.run(plan, _env(tmp_path, tree, origin, cases))


# ── restart chains ────────────────────────────────────────────

#: A program that records the order it ran in, and hands a `.sof1` forward
#: when one was carried to it — the shape NASTRAN's SOF subsystem has.
_CHAIN_TARGET = """\
#!/bin/sh
set -e
in="$1"; out="$2"
stem=$(basename "$in" .in)
echo "ran $stem" >> "$(dirname "$out")/order.txt"
if [ -f "$stem.sof1" ]; then
  cat "$stem.sof1" >> "$stem.seen"
fi
printf 'STATE-%s\\n' "$stem" > "$stem.sof1"
printf 'VALUE 1.0\\n' > "$out"
"""


def _chain_corpus(tmp_path: Path, names=('a', 'b', 'c')):
    tree = tmp_path / 'build'
    (tree / 'bin').mkdir(parents=True)
    runner = tree / 'bin' / 'runner'
    runner.write_text(_CHAIN_TARGET)
    runner.chmod(0o755)
    cases = tmp_path / 'cases'
    cases.mkdir(parents=True)
    origin = tmp_path / 'origin'
    (origin / 'cases').mkdir(parents=True)
    for n in names:
        (cases / f'{n}.in').write_text('GOOD\n')
        (origin / 'cases' / f'{n}.in.out').write_text('VALUE 1.0\n')
    return tree, origin, cases


def _chain_plan(tree: Path, cases_dir: Path, order, **over):
    return _plan(tree, cases_dir,
                 chains={'order': order, 'carry': {'as': 'sof1'}},
                 produced=({'name': '{work}/{input.stem}.out', 'as': 'out'},
                           {'name': '{work}/{input.stem}.sof1', 'as': 'sof1'},
                           {'name': '{work}/order.txt', 'as': 'order'}),
                 **over)


def test_a_chained_case_runs_its_prerequisites_FIRST(tmp_path):
    """NASTRAN's restart chains: a case needs its prerequisites' state.

    Measured on the real corpus: exactly the 19 chain members failed (of 132)
    while everything else passed — 113 PASS / 19 FAIL.
    """
    tree, origin, cases = _chain_corpus(tmp_path)
    plan = _chain_plan(tree, cases, {'c': ['a', 'b']})

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    order = (tmp_path / 'results' / 'work' / 'chain_c' / 'order.txt').read_text()
    assert order.split() == ['ran', 'a', 'ran', 'b', 'ran', 'c']
    assert res.ok


def test_the_chain_shares_one_work_directory(tmp_path):
    """The prerequisites and the final case must NOT be split.

    NASTRAN's SOF subsystem creates interconnected database files (POOL,
    ``.sof1``) that have to reside in the same working directory; running the
    prerequisites separately breaks the database linkage.
    """
    tree, origin, cases = _chain_corpus(tmp_path)
    plan = _chain_plan(tree, cases, {'c': ['a', 'b']})

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    chain = tmp_path / 'results' / 'work' / 'chain_c'
    assert (chain / 'order.txt').is_file()
    assert not (tmp_path / 'results' / 'work' / 'a').exists()


def test_the_state_is_CARRIED_forward_under_the_next_stem(tmp_path):
    """``<prev>.sof1`` is copied to ``<next>.sof1`` before the next run.

    NASTRAN's SOF subsystem looks for a file named after the CURRENT input's
    stem, so a state carried forward under its old name is not found — the
    case runs, produces nothing useful, and reports a difference.
    """
    tree, origin, cases = _chain_corpus(tmp_path)
    plan = _chain_plan(tree, cases, {'c': ['a', 'b']})

    bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    chain = tmp_path / 'results' / 'work' / 'chain_c'
    # b saw a's state (carried to b.sof1) …
    assert (chain / 'b.seen').read_text().strip() == 'STATE-a'
    # … and c saw b's (carried to c.sof1).
    assert (chain / 'c.seen').read_text().strip() == 'STATE-b'


def test_only_the_FINAL_case_is_judged(tmp_path):
    """A prerequisite's own output is scaffolding, not a verdict.

    NASTRAN's own chain runner judges the final test only; judging a
    prerequisite would report a difference against a golden that describes a
    different deck.
    """
    tree, origin, cases = _chain_corpus(tmp_path)
    plan = _chain_plan(tree, cases, {'c': ['a', 'b']})

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert [r.id for r in res.results] == ['a', 'b', 'c']
    assert [r.verdict for r in res.results] == ['pass', 'pass', 'pass']
    # a and b have no golden of their own here; they are not compared.
    assert res.counts.diff == 0


def test_a_FAILING_prerequisite_fails_the_chain(tmp_path):
    """The final case never runs on state that was never built."""
    tree, origin, cases = _chain_corpus(tmp_path)
    plan = _chain_plan(tree, cases, {'c': ['a', 'b']}, run=Run(
        kind='process', argv=('sh', '-c', 'exit 4'), cwd='{work}',
        exit_accept=(0,), case_timeout_s=5))

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    assert not res.ok
    assert res.counts.crash >= 1


# ── a corpus's per-table column model ─────────────────────────

#: A model in the corpus's own terms: which table titles exist, and for each
#: row SHAPE which token positions are physical quantities.  Taken from the
#: corpus's real output, not invented — a fixture with the wrong token count
#: only proves the model agrees with its author.
_COLUMN_MODEL = {
    'near_zero': 1e-3,
    'elemtype_line': r'F O R E L E M E N T T Y P E (.+)',
    'tables': [
        {'titles': ['DISPLACEMENTS'],
         'rows': [{'match': {'first_int': True, 'second_int': True},
                   'min_tokens': 8,
                   'fields': {'slice': [2, 8]}}]},
        {'titles': ['ELEMENTSTRESSESINLOCALELEMENTCOORDINATESYSTEM'],
         # `QUAD4` is deliberately NOT a key: the shapes below are the
         # DEFAULT, and a model is written that way because only some element
         # types differ.  A lookup that missed the default sent the whole
         # table down the fallback, which is how a declared model silently
         # stopped applying — measured on the real corpus, 3 decks.
         'by_elemtype': {'': [
             {'match': {'first_int': True, 'second_eq': 'CENTER'},
              'min_tokens': 10, 'fields': {'indices': [3, 4, 5, 7, 8, 9]}},
             {'match': {'first_eq': 'GRD'}, 'min_tokens': 10,
              'fields': {'indices': [3, 4, 5, 7, 8, 9]}},
             # A continuation row: the fiber distance leads, and the element
             # id is not repeated.  Its first token is a float.
             {'match': {'first_float': True, 'n_tokens': 8},
              'fields': {'indices': [1, 2, 3, 5, 6, 7]}},
         ]}},
    ],
}

#: The corpus's own title spellings, spaced as it prints them.
_STRESS_TITLE = ('  E L E M E N T   S T R E S S E S   I N   L O C A L   '
                 'E L E M E N T   C O O R D I N A T E   S Y S T E M')
_ELEM_QUAD4 = '                                         F O R   E L E M E N T   T Y P E   Q U A D 4'


def _field_plan(tree: Path, cases_dir: Path, **over):
    return _plan(tree, cases_dir,
                 assertions=({'kind': 'artifact', 'path': '{out}',
                              'exists': True},
                             {'kind': 'field_assertion', 'produced': '{out}',
                              'reference': '{golden}', 'drop': [],
                              'rtol': 0.05, 'model': _COLUMN_MODEL}),
                 **over)


def _run_pair(tmp_path: Path, gen: str, ref: str):
    """One case whose target copies its input to the artifact.

    A SINGLE-case corpus on purpose: the shared fixture's other two cases
    would be judged too, and their diffs would be read as this test's.
    """
    tmp_path = tmp_path / f'pair{abs(hash((gen, ref))) % 10**6}'
    tmp_path.mkdir(parents=True, exist_ok=True)
    tree, origin, cases = _corpus(tmp_path)
    for other in ('b', 'c'):
        (cases / f'{other}.in').unlink()
        (origin / 'cases' / f'{other}.in.out').unlink()
    target = tree / 'bin' / 'runner'
    target.write_text('#!/bin/sh\ncat "$1" > "$2"\n')
    target.chmod(0o755)
    (cases / 'a.in').write_text(gen)
    (origin / 'cases' / 'a.in.out').write_text(ref)
    return bench_suite.run(_field_plan(tree, cases),
                           _env(tmp_path, tree, origin, cases))


def test_the_column_model_skips_identifier_columns(tmp_path):
    """The GRID id identifies a row; it is not a quantity.

    `GRD 1 ...` and `GRD 2 ...` are different rows of the same table, so
    comparing the identifier rejects a table whose numbering moved while
    every stress on it is identical.
    """
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    res = _run_pair(tmp_path,
                    head + 'GRD       1  -5.000E-02  1.0  2.0  3.0  -0.73  4.0  5.0  6.0\n',
                    head + 'GRD       2  -5.000E-02  1.0  2.0  3.0  -0.73  4.0  5.0  6.0\n')
    assert res.ok, res.output


def test_the_ANGLE_column_is_skipped_but_the_stresses_are_not(tmp_path):
    """The principal-stress ANGLE is derived; the stresses are not.

    Measured on the real corpus: a ULP wobble in a near-zero denominator
    flips the angle by tens of degrees while every stress on the row agrees.
    A model read as "drop this line" would also stop comparing those
    stresses, which is the gate quietly relaxed — so the model names COLUMN
    POSITIONS, and this pins both halves.
    """
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    angle_only = _run_pair(tmp_path,
                           head + 'GRD  1  -5.000E-02  1.0  2.0  3.0  -0.73  4.0  5.0  6.0\n',
                           head + 'GRD  1  -5.000E-02  1.0  2.0  3.0  85.50  4.0  5.0  6.0\n')
    assert angle_only.ok, angle_only.output

    a_stress = _run_pair(tmp_path,
                         head + 'GRD  1  -5.000E-02  1.0  2.0  3.0  -0.73  4.0  5.0  6.0\n',
                         head + 'GRD  1  -5.000E-02  1.0  2.0  9.0  -0.73  4.0  5.0  6.0\n')
    assert not a_stress.ok, 'a real stress difference must still fail'


def test_a_near_zero_component_is_compared_ABSOLUTELY(tmp_path):
    """A theoretical zero's relative error is meaningless.

    The free-expansion thermal decks are exactly this: components of ~1e-7
    whose ratio wobbles by 40% with no physical consequence.  A comparison
    that used rtol on them rejects the deck; one that used only atol would
    stop catching a real difference on a REAL magnitude.
    """
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    res = _run_pair(tmp_path,
                    head + 'GRD  1  -5.000E-02  9.53E-07  2.38E-07  1.0  0.0  4.0  5.0  6.0\n',
                    head + 'GRD  1  -5.000E-02  1.34E-06  3.33E-07  1.0  0.0  4.0  5.0  6.0\n')
    assert res.ok, res.output


def test_a_real_difference_on_a_REAL_magnitude_still_fails(tmp_path):
    """The near-zero rule must not become a general amnesty."""
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    res = _run_pair(tmp_path,
                    head + 'GRD  1  -5.000E-02  1.0  2.0  3.0  0.0  4.0  5.0  6.0\n',
                    head + 'GRD  1  -5.000E-02  1.0  2.0  3.0  0.0  4.0  5.0  99.0\n')
    assert not res.ok
    assert res.counts.diff == 1


def test_an_elemtype_the_model_does_not_name_takes_the_DEFAULT(tmp_path):
    """Measured: the real corpus's model names only `BAR`.

    Every other element type (QUAD4, TRIA3, ...) must take the default row
    shapes.  Requiring the model to enumerate them made `_fields_for` return
    nothing, the whole table fell through to the line comparison, and three
    decks that the retired program passed reported diffs.
    """
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    res = _run_pair(tmp_path,
                    head + 'GRD  1  -5.000E-02  6.6E-05  2.0E-06  1.0  -85.53  4.0  5.0  6.0\n',
                    head + 'GRD  1  -5.000E-02  6.7E-05  1.6E-06  1.0  -85.59  4.0  5.0  6.0\n')
    assert res.ok, res.output


def test_a_row_no_rule_matches_is_COMPARED_not_skipped(tmp_path):
    """An unrecognised row falls back to the numeric comparison.

    The alternative — treat it as "not declared, therefore not judged" —
    turns every shape the model forgot into a region nobody checks, which
    reads exactly like a region that passed.
    """
    head = _STRESS_TITLE + '\n' + _ELEM_QUAD4 + '\n'
    res = _run_pair(tmp_path,
                    head + 'SOME UNKNOWN ROW 1.0 2.0\n',
                    head + 'SOME UNKNOWN ROW 1.0 9.0\n')
    assert not res.ok, 'an unrecognised row must still be compared'


# ── a suite run's own CPU ─────────────────────────────────────

def test_a_suite_run_reports_a_MEASURED_cpu_not_zero(tmp_path):
    """The printed CPU total must be a number something measured.

    Measured on the real corpus: a suite corpus printed `Benchmark Total CPU
    time: 0.000s` while its ctest run took minutes — the per-case path
    measured, the suite path never did, and `_cpu_total` summed the zeros it
    found.  That line is what the performance comparison READS, so a
    fabricated zero is worse than no line: it reads as a fast run.
    """
    tree, origin, cases = _corpus(tmp_path)
    target = tree / 'bin' / 'runner'
    # A suite runner: it burns CPU, then reports one test per case.
    target.write_text(
        '#!/bin/sh\n'
        'i=0; while [ $i -lt 200000 ]; do i=$((i+1)); done\n'
        'echo "1: test a ... Passed"\n'
        'echo "1: test b ... Passed"\n'
        'echo "1: test c ... Passed"\n'
        'echo "100% tests passed, 0 tests failed out of 3"\n')
    target.chmod(0o755)
    plan = _plan(tree, cases,
                 cases={'kind': 'build_system_tests', 'tests': 'protocol.tests'},
                 inputs={},
                 run=Run(kind='suite', argv=('{target}',), cwd='{tree}',
                         jobs=1, exit_accept=(0,), case_timeout_s=60),
                 produced=(), golden=Golden(source='none', root='{origin}',
                                            path='', stamp='s'),
                 assertions=())

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    cpu = float(res.output.split('Benchmark Total CPU time:')[1].split('s')[0])
    assert cpu > 0.0, (
        f'the suite path reported {cpu}s for a run that did work — the total '
        f'is not measured on this path')


def test_a_suite_cpu_is_not_counted_ONCE_PER_CASE(tmp_path):
    """The measurement belongs to the RUN, not to each case in it.

    Handing the suite's CPU to every case makes the printed total N times the
    real one for an N-case suite, which is the same fabricated number in the
    other direction.
    """
    tree, origin, cases = _corpus(tmp_path)
    target = tree / 'bin' / 'runner'
    target.write_text(
        '#!/bin/sh\n'
        'i=0; while [ $i -lt 200000 ]; do i=$((i+1)); done\n'
        'for t in a b c; do echo "1: test $t ... Passed"; done\n'
        'echo "100% tests passed, 0 tests failed out of 3"\n')
    target.chmod(0o755)
    plan = _plan(tree, cases,
                 cases={'kind': 'build_system_tests', 'tests': 'protocol.tests'},
                 inputs={},
                 run=Run(kind='suite', argv=('{target}',), cwd='{tree}',
                         jobs=1, exit_accept=(0,), case_timeout_s=60),
                 produced=(), golden=Golden(source='none', root='{origin}',
                                            path='', stamp='s'),
                 assertions=())

    res = bench_suite.run(plan, _env(tmp_path, tree, origin, cases))

    cpu = float(res.output.split('Benchmark Total CPU time:')[1].split('s')[0])
    # ONE invocation, so the total is one run's CPU — not three.  A bound
    # rather than an equality: the exact figure depends on the machine.
    assert 0.0 < cpu < 5.0, (
        f'the suite ran ONCE but reported {cpu}s — the run-level measurement '
        f'is being counted per case')
