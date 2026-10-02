"""A corpus's ACCEPTANCE is data, like its build already is.

The build half of this repo moved its per-corpus facts out of Python and into
a committed protocol: which units are the corpus's own (``own_roots``), what
links (``products``), what the build system registers (``tests``), what a test
READS (``support_files``).  The verification half did not — three corpora keep
700~800 lines of Python each that hardcode the run command, the input list,
the comparison algorithm, the tolerances, the volatile-line filters and the
verdict rules, and the harness asks those scripts four questions through
imported callables (``bench_argv`` / ``bench_origin_ready`` /
``bench_save_origin`` / ``bench_parse_cpu``).

This module is the shape that replaces that: one declaration per corpus, read
by ONE mechanism.  It is a standalone file rather than a field of the private
protocol because the plan has NO variant dimension — ``merge_variants`` exists
to merge a protocol's fortran and cpp halves, and it silently dropped
``own_roots`` and ``tests`` once already.  A file with no variants cannot
repeat that.

What these tests pin is the part that decides whether the mechanism can be
trusted at all: the plan is REFUSED when it could produce a vacuous verdict.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from scripts_v2.private_protocol import TREE
from scripts_v2.verification_plan import (
    Golden,
    PlanError,
    Run,
    Target,
    VerificationPlan,
)


_REPO = Path(__file__).resolve().parents[2]


def _plan(**over) -> VerificationPlan:
    """A minimal plan that is VALID, so each test can spoil one thing."""
    kw = dict(
        plan_version=1,
        target=Target(kind='product', product='nastran'),
        cases={'kind': 'one_per_dir', 'root': '${TREE}/../verification',
               'id': {'from': 'dirname'}, 'input': {'name': '{id}.inp'}},
        inputs={'from': 'case_dir'},
        staging=(),
        run=Run(kind='process', argv=('{target}', '{input.name}'),
                cwd='{work}', exit_accept=(0, 2), case_timeout_s=300),
        produced=({'name': '{input.stem}.out', 'as': 'out'},),
        golden=Golden(source='reference_run', root='{origin}',
                      path='{case_id}/{input.stem}.out'),
        assertions=({'kind': 'artifact', 'path': '{out}', 'exists': True},),
        report={'repeats': 1},
        summary={'require_zero': ('diff', 'crash', 'timeout'),
                 'require_min': {'pass': 1}},
    )
    kw.update(over)
    return VerificationPlan(**kw)


# ── the round trip ────────────────────────────────────────────

def test_a_plan_survives_a_json_round_trip():
    plan = _plan()
    back = VerificationPlan.from_json(json.loads(json.dumps(plan.to_json())))
    assert back.to_json() == plan.to_json()


def test_a_plan_rides_the_same_gzip_the_protocol_does(tmp_path):
    """Committed gzipped, expanded on use — the protocol's own treatment."""
    packed = tmp_path / 'verification_nastran.json.gz'
    with gzip.open(packed, 'wt', encoding='utf-8') as fh:
        json.dump(_plan().to_json(), fh)

    plain = tmp_path / 'verification_nastran.json'
    assert not plain.is_file()
    loaded = VerificationPlan.load(plain)

    assert loaded.target.product == 'nastran'
    # Expanding it is what makes the plain file the thing downstream reads.
    assert plain.is_file()


# ── V0: a verdict with no checks behind it is not a pass ──────

def test_a_plan_that_declares_no_minimum_is_REFUSED():
    """The rule the whole mechanism hangs on.

    Measured today: two of the three corpora's summary lines are read as
    ``p=0`` by ``edd.count.BenchCounts.parse`` — ``PASS: 215, FAIL: 0,
    TOTAL: 215`` fails on ``int('215,')``, and MYSTRAN's is ANSI-wrapped.
    With ``diff=0, crash=0, timeout=0`` as well, ``is_clean()`` returns True,
    so a run nobody could see the results of reads as a clean one.  A plan
    must therefore say what it requires to have happened, and a plan that
    says nothing must be rejected rather than defaulted to zero.
    """
    bad = _plan(summary={'require_zero': ('diff', 'crash', 'timeout')})

    assert any('require_min' in p for p in bad.problems())


def test_a_minimum_that_requires_nothing_is_also_refused():
    """``{'pass': 0}`` reads as a declaration and is not one."""
    bad = _plan(summary={'require_zero': ('diff',), 'require_min': {'pass': 0}})

    assert any('require_min' in p for p in bad.problems())


def test_the_valid_plan_has_no_problems():
    assert _plan().problems() == []


def test_a_per_case_run_must_say_what_to_STAGE():
    """Otherwise the workload reads no input and can report a clean pass.

    Measured on the runner's first version: with staging ignored, all three
    fixture cases passed, including one whose input asked for a value that
    must differ from the golden.
    """
    bad = _plan(inputs={})

    assert any('inputs.from' in p for p in bad.problems())


def test_a_suite_run_need_not_stage_anything():
    """Its registrations carry their own commands (LAPACK)."""
    ok = _plan(run=Run(kind='suite', argv=('ctest', '-V'), cwd='{target}',
                       exit_accept=(0,), case_timeout_s=60), inputs={},
               golden=Golden(source='none', root='{origin}', path='',
                             stamp='self_verifying.origin'),
               assertions=())
    assert ok.problems() == []


def test_a_suite_that_BINDS_a_width_must_declare_it():
    """The width is part of the measurement, so it cannot be left to the box.

    Measured: the same ``src/``-independent Fortran corpus reported 162.62s
    when its 215 drivers ran 24-wide and 113.58s when they ran 8-wide — a
    1.43x spread that is pure measurement artifact.  The plan declared
    ``jobs: 8`` and the harness bound the BUILD policy ("every logical core")
    instead, so the declared width was read by nothing and every number this
    corpus produced was at a width nobody chose.
    """
    undeclared = _plan(
        run=Run(kind='suite', argv=('ctest', '-j', '{jobs}', '-V'),
                cwd='{target}', exit_accept=(0,), case_timeout_s=60),
        inputs={},
        golden=Golden(source='none', root='{origin}', path='',
                      stamp='self_verifying.origin'),
        assertions=())

    assert any('run.jobs' in p for p in undeclared.problems())

    declared = _plan(
        run=Run(kind='suite', argv=('ctest', '-j', '{jobs}', '-V'),
                cwd='{target}', jobs=8, exit_accept=(0,),
                case_timeout_s=60),
        inputs={},
        golden=Golden(source='none', root='{origin}', path='',
                      stamp='self_verifying.origin'),
        assertions=())

    assert declared.problems() == []


def test_a_suite_that_does_NOT_bind_a_width_need_not_declare_one():
    """Only a plan that actually binds ``{jobs}`` owes a width."""
    quiet = _plan(
        run=Run(kind='suite', argv=('ctest', '-V', '--timeout', '60'),
                cwd='{target}', exit_accept=(0,), case_timeout_s=60),
        inputs={},
        golden=Golden(source='none', root='{origin}', path='',
                      stamp='self_verifying.origin'),
        assertions=())

    assert quiet.problems() == []


def test_the_declared_width_is_what_the_runner_BINDS(tmp_path):
    """The guard is worth nothing if the binding still ignores the plan.

    This is the half that actually broke: `env.jobs` came from the build
    policy, so a plan could declare any width and the run would use the core
    count.  Pinned against the committed plan rather than a fixture, because
    the fixture is not what the gate runs.

    The plan is read from the COMMITTED `.gz`, staged into a tmp dir.  It used
    to be read from `build_lapack/`, which is a build tree: when one had not
    been built the test silently skipped — a check that only runs on a machine
    where someone has built a corpus is not a check.  `plan_path` resolves
    beside the protocol, so pointing `protocol` at the staged copy is enough.
    """
    import gzip
    import shutil

    from scripts_v2.edd import bench

    src_gz = _REPO / 'build_lapack' / 'verification_plan.json.gz'
    proto_gz = _REPO / 'build_lapack' / 'protocol_fortran.json.gz'
    assert src_gz.is_file(), f'the committed plan is missing: {src_gz}'
    assert proto_gz.is_file(), f'the committed protocol is missing: {proto_gz}'
    tree = tmp_path / 'build_lapack'
    tree.mkdir()

    def _unpack(gz: Path, name: str) -> Path:
        out = tmp_path / name
        with gzip.open(gz, 'rb') as fi, open(out, 'wb') as fo:
            shutil.copyfileobj(fi, fo)
        return out

    # Both from the COMMITTED `.gz`.  `plan_path` resolves beside the protocol,
    # so they are staged together under the names each is looked up by.
    proto = _unpack(proto_gz, 'protocol_fortran.json')
    _unpack(src_gz, 'verification_plan.json')

    cfg = {'protocol': str(proto),
           'tree_root': str(tree), 'target_dir': str(tree), 'jobs': 1}
    plan = bench.load_plan(cfg)
    assert plan is not None, 'the committed plan did not load'

    env = bench.plan_env(plan, tree, cfg)

    assert plan.run.jobs >= 1, 'the committed plan must declare its width'
    assert env.jobs == plan.run.jobs, (
        f'the plan declares {plan.run.jobs} but the runner would use '
        f'{env.jobs} — the declared width is being discarded')


# ── the corpus's own product is the target ────────────────────

def test_a_product_target_must_name_the_product():
    """MYSTRAN and NASTRAN are executables; LAPACK is a built tree."""
    bad = _plan(target=Target(kind='product', product=''))
    assert any('product' in p for p in bad.problems())

    assert _plan(target=Target(kind='tree')).problems() == []


def test_a_target_kind_that_is_neither_is_refused():
    bad = _plan(target=Target(kind='whatever'))
    assert any('kind' in p for p in bad.problems())


# ── path spelling, the rule the protocol already enforces ─────

def test_a_bare_dollar_is_refused_wherever_it_appears():
    """Same rule, same reason: a shell would read it as its own variable."""
    bad = _plan(produced=({'name': '$HOME/out', 'as': 'out'},))

    assert any('bare "$"' in p for p in bad.problems())


def test_a_root_must_be_a_binding_not_a_literal_path():
    """``{origin}`` / ``${TREE}`` name a ROOT; an absolute path does not.

    Written the other way the plan is not portable and, worse, reads as if it
    were: it points at whichever tree happened to be beside the capture.
    """
    bad = _plan(golden=Golden(source='reference_run', root='/tmp/somewhere',
                              path='{case_id}/{input.stem}.out'))

    assert any('root' in p for p in bad.problems())
    assert _plan(golden=Golden(source='reference_run', root=TREE,
                              path='{case_id}/{input.stem}.out')).problems() == []


def test_a_golden_source_that_is_neither_is_refused():
    bad = _plan(golden=Golden(source='hmm', root='{origin}', path='x'))
    assert any('source' in p for p in bad.problems())


def test_a_self_verifying_corpus_declares_no_golden_without_a_stamp():
    """``source: none`` still has to say what makes the origin usable."""
    bad = _plan(golden=Golden(source='none', root='{origin}', path=''))
    assert any('stamp' in p for p in bad.problems())


# ── the run shape ─────────────────────────────────────────────

def test_a_process_run_needs_argv_and_an_accept_set():
    bad = _plan(run=Run(kind='process', argv=(), cwd='{work}',
                        exit_accept=(), case_timeout_s=300))
    assert any('argv' in p for p in bad.problems())


def test_a_run_kind_that_is_neither_process_nor_suite_is_refused():
    bad = _plan(run=Run(kind='fork', argv=('x',), cwd='{work}',
                        exit_accept=(0,), case_timeout_s=1))
    assert any('kind' in p for p in bad.problems())


def test_a_plan_from_another_version_is_refused_not_coerced():
    with pytest.raises(PlanError, match='version'):
        VerificationPlan.from_json({**_plan().to_json(), 'plan_version': 99})


def test_missing_required_sections_are_named():
    d = _plan().to_json()
    del d['run']
    with pytest.raises(PlanError, match='run'):
        VerificationPlan.from_json(d)


def test_a_plan_is_readable_by_a_consumer_that_knows_only_json(tmp_path: Path):
    """Written to disk it is plain JSON, not a Python repr."""
    p = tmp_path / 'verification_demo.json'
    _plan().save(p)
    d = json.loads(p.read_text())
    assert d['target'] == {'kind': 'product', 'product': 'nastran'}
    assert d['run']['exit_accept'] == [0, 2]


# ── restart chains: order AND handover ────────────────────────

def test_a_chain_with_no_carry_rule_is_refused():
    """A shared work directory is half of it; the handover is the other half.

    Measured on NASTRAN: its SOF subsystem looks for the restart state under
    the CURRENT case's own name, so prerequisites that run in one directory
    and hand nothing forward reproduce exactly the 19 failures the chains
    exist to fix.  A plan that declares the first half and not the second is
    a plan that does not run.
    """
    bad = _plan(chains={'order': {'c': ['a', 'b']}}).problems()
    assert any('carry' in p for p in bad), bad


def test_a_carry_rule_naming_an_artifact_that_does_not_exist_is_refused():
    """The carried file IS one of the plan's produced artifacts.

    Naming it by a raw suffix instead would let the plan and the artifacts
    disagree about what is being handed forward, silently.
    """
    bad = _plan(chains={'order': {'c': ['a']},
                        'carry': {'as': 'sof1'}}).problems()
    assert any('sof1' in p for p in bad), bad


def test_a_declared_chain_is_accepted_and_survives_a_round_trip():
    plan = _plan(chains={'order': {'c': ['a', 'b']}, 'carry': {'as': 'out'}})
    assert plan.problems() == []

    again = VerificationPlan.from_json(plan.to_json())
    assert again.chains == {'order': {'c': ['a', 'b']},
                            'carry': {'as': 'out'}}
    assert again.problems() == []


def test_a_case_that_is_its_own_prerequisite_is_refused():
    bad = _plan(chains={'order': {'c': ['c']},
                        'carry': {'as': 'out'}}).problems()
    assert any('itself' in p for p in bad), bad


# ── the old mechanism must not come back ──────────────────────

def test_no_per_corpus_benchmark_program_exists():
    """A corpus's acceptance is a PLAN, not a program.

    Each corpus had 700~800 lines of Python describing how it is run and
    judged, and the harness imported four callables out of them.  All of it
    is data now.  A per-corpus benchmark program reappearing means the
    mechanism has an escape hatch again — and the one it had is what made
    three programs impossible to delete: the facts existed only inside them.
    """
    repo = Path(__file__).resolve().parents[2]
    found = sorted(
        str(p.relative_to(repo)) for p in repo.glob('.github/skills/*benchmark*'))
    assert not found, (
        'a per-corpus benchmark skill is back; corpus acceptance belongs in '
        f'the corpus\'s plan (build_<corpus>/verification_plan.json): {found}')
    for stray in ('scripts_v2/edd/bench_hooks.py',):
        assert not (repo / stray).exists(), stray


def test_the_declaration_is_READ_never_imported():
    """A corpus states its comparison rules as VALUES.

    The capture used to `import` the corpus's Python to read them, which is a
    mechanism that runs a corpus's code to learn a number.  The extractor
    therefore may not import a declaration module at all.
    """
    import ast
    repo = Path(__file__).resolve().parents[2]
    src = repo / 'scripts_v2' / 'onboard' / 'extract.py'
    tree = ast.parse(src.read_text())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in ('exec_module', 'spec_from_file_location'):
                bad.append(node.lineno)
    assert not bad, (
        f'extract.py imports a module to read a declaration (lines {bad}); a '
        'declaration is data, and code must not be executed to read it')


# ── the template the skill fills in ───────────────────────────

def _template() -> dict:
    import json
    from pathlib import Path
    return json.loads(
        (Path(__file__).resolve().parents[2] / '.github' / 'skills'
         / 'onboard-corpus' / 'reference'
         / 'verification-plan-template.json').read_text())


def _without_prose(node):
    """The template with every ``_``-prefixed key removed, recursively.

    ``_README`` and its siblings are the annotations; every other key is the
    plan.  What is left must be a plan the mechanism ACCEPTS, which is the
    only way an annotated template can be trusted: a shape a reader would
    copy but `problems()` refuses is worse than no template.
    """
    if isinstance(node, dict):
        return {k: _without_prose(v) for k, v in node.items()
                if not k.startswith('_')}
    if isinstance(node, list):
        return [_without_prose(x) for x in node]
    return node


def test_the_template_is_a_plan_the_mechanism_ACCEPTS():
    """The skill's job is to fill this in, so it must be an accepted plan.

    Annotated, and every annotation is a `_`-prefixed key that the schema
    ignores.  Stripping them leaves a plan — and it has to be one that
    `problems()` passes, because a template whose shape is refused teaches
    the skill a shape it will have to unlearn.
    """
    plan = _without_prose(_template())

    assert VerificationPlan.from_json(plan).problems() == []


def test_the_template_declares_EVERY_section():
    """A template missing a section cannot teach that section.

    Measured: `staging` was dropped by a reshape and every test still passed,
    because the schema has a default for it — so the one section a skill most
    needs the SHAPE of (the project's own preparation, the difference between
    a run and a run that writes nothing) was silently absent from the
    template.  Every section the mechanism reads must be present.
    """
    import dataclasses
    from scripts_v2.verification_plan import VerificationPlan
    tmpl = _template()
    missing = [f.name for f in dataclasses.fields(VerificationPlan)
               if f.name not in tmpl and f.name not in ('provenance', 'comment')]
    assert not missing, f'the template omits: {missing}'


def test_the_template_NAMES_no_corpus():
    """It is the shape of a plan, not any corpus's plan.

    A template naming a corpus is one a reader copies the corpus's facts out
    of — and the mechanism would then be carrying that corpus's numbers,
    which is the whole thing the plan exists to stop.
    """
    import re
    text = json.dumps(_template())
    found = re.findall(r'\b(nastran|mystran|lapack)\b', text, re.I)
    assert not found, (
        f'the template names a corpus ({sorted(set(found))}); it must '
        'describe the SHAPE, with placeholders')


def test_every_section_carries_its_own_annotation():
    """Every top-level section explains itself.

    The protocol template's convention, and load-bearing here: the value of a
    field like `atol` is a measurement only its project can make, so what the
    skill needs is not the example but the reason.
    """
    tmpl = _template()
    # `provenance` and `comment` are free text: their VALUE is the guidance,
    # so they are required to be non-empty rather than to have a sibling.
    free_text = {'provenance', 'comment'}

    def annotated(value) -> bool:
        # Either a sibling `_<section>`, or a `_`-key inside it — the two
        # conventions the protocol template already uses.
        return (isinstance(value, dict)
                and any(kk.startswith('_') for kk in value))

    missing = [k for k, v in tmpl.items()
               if not k.startswith('_') and k not in free_text
               and not annotated(v)
               and f'_{k}' not in tmpl]
    empty = [k for k in free_text if not (tmpl.get(k) or '').strip()]
    assert not missing, f'sections with no annotation: {missing}'
    assert not empty, f'free-text fields left empty: {empty}'


def test_a_tree_target_is_found_from_EITHER_root(tmp_path):
    """The two callers hand `plan_env` different roots.

    The EDD flow passes `<target>/curr` — the build it just made — and a
    caller with the whole corpus passes `<target>`.  Resolving only from the
    tree root meant the EDD flow looked for `<target>/curr/curr/build`, found
    no registrations, and reported the suite clean with ZERO checks behind
    it.  Measured on the gate's LAPACK run.
    """
    from scripts_v2.edd import bench
    from scripts_v2.verification_plan import Golden, Run, Target

    # A corpus whose build system put its registrations under `curr/build`.
    (tmp_path / 'curr' / 'build').mkdir(parents=True)
    (tmp_path / 'curr' / 'build' / 'CTestTestfile.cmake').write_text('')
    plan = VerificationPlan(
        target=Target(kind='tree'),
        cases={'kind': 'build_system_tests', 'tests': 'protocol.tests'},
        inputs={},
        run=Run(kind='suite', argv=('ctest', '-V'), cwd='{target}',
                jobs=1, exit_accept=(0,), case_timeout_s=10),
        golden=Golden(source='none', root='{origin}', path='', stamp='s'),
        summary={'require_zero': ('diff',), 'require_min': {'pass': 1}})
    cfg = {'target_dir': str(tmp_path), '_config_dir': tmp_path}

    for root in (tmp_path, tmp_path / 'curr'):
        env = bench.plan_env(plan, root, cfg,
                             origin_dir=tmp_path / 'origin_release')
        assert (env.target / 'CTestTestfile.cmake').is_file(), (
            f'handed {root.name!r}, the tree target resolved to '
            f'{env.target} — where there are no registrations')
