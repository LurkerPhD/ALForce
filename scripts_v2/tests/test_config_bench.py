"""Tests for config loading and bench helpers (edd/config.py, edd/bench.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import bench  # noqa: E402
from edd import config as cfg  # noqa: E402


# ── load_config ───────────────────────────────────────────────
def test_load_config_missing_file():
    with pytest.raises(SystemExit):
        cfg.load_config(Path('/nonexistent/config.json'))


def test_load_config_minimal(tmp_path):
    p = tmp_path / 'c.json'
    p.write_text('{"target_dir": "/tmp/x"}')
    c = cfg.load_config(p, resolve_plan_now=False)
    assert c['target_dir'] == Path('/tmp/x')
    assert c['_config_dir'] == tmp_path.resolve()
    # defaults filled
    assert c.get('include_dirs') == []
    assert c.get('pipeline_args') == []
    assert c.get('_config_dir') == tmp_path.resolve()


def test_load_config_bad_json(tmp_path):
    p = tmp_path / 'c.json'
    p.write_text('{not json')
    with pytest.raises(SystemExit):
        cfg.load_config(p)


def test_resolve_script_abs_and_rel(tmp_path):
    c = {'_config_dir': tmp_path}
    assert cfg.resolve_script('/abs/path.py', c) == Path('/abs/path.py')
    assert cfg.resolve_script('sub/x.py', c) == tmp_path / 'sub' / 'x.py'
    # fallback to PROJECT_ROOT when _config_dir is absent
    assert cfg.resolve_script('x.py', {}) == cfg.PROJECT_ROOT / 'x.py'


def test_benchmark_script_required():
    with pytest.raises(SystemExit):
        cfg.benchmark_script_path({})


def test_benchmark_script_override(tmp_path):
    c = {'_config_dir': tmp_path, 'benchmark_script': 'my_bench.py'}
    assert cfg.benchmark_script_path(c) == tmp_path / 'my_bench.py'


def test_tuning_defaults():
    t = cfg.Tuning()
    assert t.max_fix_attempts == 2
    assert t.max_verify_retries == 3
    assert 'BUILD_FAIL' in t.fix_trigger_states
    assert 'PASS' not in t.retry_reset_states


def test_tuning_load_overrides(monkeypatch, tmp_path):
    from edd import config as cfg_mod
    p = tmp_path / 'config.json'
    p.write_text('{"edd": {"max_fix_attempts": 5, "retry_reset_states": ["WIP"]}}')
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', tmp_path)
    t = cfg_mod.Tuning.load()
    assert t.max_fix_attempts == 5
    assert t.retry_reset_states == ('WIP',)
    assert t.max_verify_retries == 3  # untouched default


def test_tuning_load_missing_config(monkeypatch, tmp_path):
    from edd import config as cfg_mod
    monkeypatch.setattr(cfg_mod, 'PROJECT_ROOT', tmp_path)
    assert cfg_mod.Tuning.load().max_fix_attempts == 2  # defaults


# ── bench helpers ─────────────────────────────────────────────
def test_extract_fail_details_bench_failures():
    out = """PASS: 130
        FAIL D11-01-1B 10 diffs
        TIMEOUT T03-13-1A 10.0s"""
    d = bench.extract_fail_details(out, bench_ok=False)
    assert 'FAIL' in d and 'T03-13-1A' in d


def test_extract_fail_details_bench_ok_but_fail_line():
    out = 'FAIL D11-01-1B 10 diffs'
    d = bench.extract_fail_details(out, bench_ok=True)
    assert '10 diffs' in d


def test_extract_fail_details_ok_empty():
    assert bench.extract_fail_details('PASS: 131', True) == ''


def _planned_corpus(tmp_path, name='D01-00-0A'):
    """A corpus described by a plan, with one case and one golden slot.

    The origin path is the PLAN's now, so these contracts are pinned against a
    plan rather than against a benchmark script the harness used to import.
    """
    import json
    build = tmp_path / 'build'
    (build / 'bin').mkdir(parents=True)
    (build / 'bin' / 'nastran').write_text('#!/bin/sh\nexit 0\n')
    (build / 'bin' / 'nastran').chmod(0o755)
    case_dir = tmp_path / 'verification' / name
    case_dir.mkdir(parents=True)
    # The corpus's own spelling: lowercased with its dashes removed,
    # which is what the capture derives and what the plan declares.
    (case_dir / f"{name.lower().replace('-', '')}.inp").write_text('INP\n')
    proto = build / 'protocol_fortran.json'
    proto.write_text(json.dumps({
        'protocol_version': 1, 'compilation': [], 'generated_inputs': [],
        'products': [{'output': '${TREE}/bin/nastran', 'kind': 'exe',
                      'objects': ['a']}]}))
    plan = build / 'verification_plan.json'
    plan.write_text(json.dumps({
        'plan_version': 1,
        'target': {'kind': 'product', 'product': 'nastran'},
        'cases': {'kind': 'one_per_dir', 'root': str(tmp_path / 'verification'),
                  'id': {'from': 'dirname'},
                  'input': {'name': '{stem}.inp',
                            'id_spelling': {'lower': True,
                                            'remove': '-'}}},
        'inputs': {'from': 'case_dir'},
        'staging': [],
        'run': {'kind': 'process', 'argv': ['{target}', '{input.name}'],
                'cwd': '{work}', 'exit_accept': [0], 'case_timeout_s': 60},
        'produced': [{'name': '{input.stem}.out', 'as': 'out'}],
        # Same spelling as the artifact, which is the corpus's own:
        # a golden is the reference run's output, so it is named
        # whatever the run named it.
        'golden': {'source': 'reference_run', 'root': '{origin}',
                   'path': '{input.stem}.out'},
        'assertions': [],
        'report': {'repeats': 1},
        'summary': {'require_zero': ['diff'], 'require_min': {'pass': 1}},
    }))
    return {'protocol': str(proto), 'target_dir': str(build),
            '_config_dir': tmp_path, 'tree_root': str(build)}


def test_origin_ready(tmp_path):
    """An origin is ready only when EVERY declared case has its golden.

    The old check was "is there any .out under here", which read a killed
    reference run leaving one file of many as ready — and the cases without a
    golden were then scored as runtime-only passes.
    """
    cfg = _planned_corpus(tmp_path)
    origin = tmp_path / 'origin'
    origin.mkdir()
    assert not bench.origin_ready(origin, cfg)

    (origin / 'd01000a.out').write_text('{}')
    assert bench.origin_ready(origin, cfg)


def test_a_corpus_with_no_plan_has_no_origin(tmp_path):
    """No plan means no declared origin: the honest answer, not a fallback."""
    assert not bench.origin_ready(tmp_path, {'_config_dir': tmp_path})


def test_save_origin_is_a_no_op_when_the_reference_FAILED(tmp_path):
    """A failed reference run captures NOTHING.

    Returning a count for a failed run would hand the ED loop an origin that
    silently misjudges every later batch — the rule the corpus's own hook had
    to remember, now true by construction.
    """
    cfg = _planned_corpus(tmp_path)
    results = tmp_path / 'results'
    (results / 'D11-01-1A').mkdir(parents=True)
    (results / 'D11-01-1A' / 'D11-01-1A.out').write_text('{}')

    assert bench.save_origin(results, tmp_path / 'origin', cfg, ok=False) == 0
    assert not (tmp_path / 'origin' / 'D11-01-1A').exists()


# ── origin build parallelism ──────────────────────────────────
# The entry points resolve --jobs (CLI default = every logical core, a config
# "jobs" value overrides it) and store it on args.  bench.py read cfg["jobs"]
# directly instead, so every config that leaves it null — the normal spelling,
# shipped by BOTH f2c_lapack.json and f2c_nastran95.json — built the origin
# single-threaded: one f951 on a 24-core box, ~6% CPU, tens of minutes.
_NO_ATTR = object()   # args object without a ``jobs`` attribute at all


def _code_strings(path):
    """Every string constant in *path*'s CODE, excluding docstrings.

    Comments never reach the AST, and a module/function/class docstring is
    documentation — naming a corpus there to explain a past defect is fine.
    What must not exist is a corpus name in an expression, which is what a
    dispatch branch is made of.
    """
    import ast
    tree = ast.parse(path.read_text())
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            body = getattr(node, 'body', None)
            if body and isinstance(body[0], ast.Expr) \
                    and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                docstrings.add(id(body[0].value))
    return [(n.value, n.lineno) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and id(n) not in docstrings]


def test_origin_jobs_is_a_policy_with_no_override():
    """Parallelism for the origin build is all cores, and cannot be dialled down.

    The defect this pins is the opposite of a knob: ``ensure_origin`` used to
    read ``cfg['jobs'] or 1``, so every config that leaves the field null —
    the normal spelling, shipped by both f2c_lapack.json and
    f2c_nastran95.json — built the origin single-threaded, one f951 at a time
    on a 24-core box (~6% CPU, tens of minutes).

    The fix was not to make the read correct but to DELETE the read:
    ``origin_jobs`` now delegates to ``runner._resolve_jobs``, which returns
    every logical core and takes no override.  So the guard is that no input
    can lower it — a cfg value, an args value, or a disagreement between them
    all resolve to the same answer.  A future change that reintroduces a knob
    fails here.
    """
    import os

    class _Ctx:
        def __init__(self, cfg_jobs, args_jobs=_NO_ATTR):
            self.cfg = {'jobs': cfg_jobs}
            ns = {} if args_jobs is _NO_ATTR else {'jobs': args_jobs}
            self.args = type('A', (), ns)()

    cores = max(1, os.cpu_count() or 1)
    for cfg_jobs, args_jobs in [(None, _NO_ATTR), (None, None), (None, 0),
                                (None, 1), (1, 1), (8, 3), (8, 24), (24, 1)]:
        assert bench.origin_jobs(_Ctx(cfg_jobs, args_jobs)) == cores, (
            f'cfg={cfg_jobs!r} args={args_jobs!r} lowered the origin build '
            f'below {cores} cores')


def test_ensure_origin_builds_with_every_core(tmp_path):
    """The wiring, not just the helper: the defect was ``ensure_origin``
    reading cfg directly, so a test that only calls ``origin_jobs`` cannot
    see it."""
    import os

    got = {}
    b = type('B', (), {})()
    b._get_flags = lambda mode: ('-O2', '-O2')
    b._setup_build_dir = lambda d, cpp_candidates_dir=None: None

    def _build_fort(build_dir, jobs, fflags, clean=False):
        got['jobs'] = jobs
        return False, 'stop here — the recorded jobs is all we assert'
    b._build_fort = _build_fort

    ctx = type('C', (), {})()
    ctx.cfg = {'jobs': None}
    ctx.args = type('A', (), {'jobs': None})()
    ctx.origin_dir = tmp_path / 'origin'
    ctx.builder = b
    ctx.binary_name = 'x'
    assert bench.ensure_origin(ctx) is False
    assert got['jobs'] == max(1, os.cpu_count() or 1)


def test_benchmark_contract_does_not_know_any_corpus_name():
    """The benchmark contract must not name a corpus.

    The defect this pins: bench.py built one corpus's argv inline and added
    another corpus's flags by testing the benchmark script's *name*
    (``if 'nastran95' in str(bscript)``).  That is both a corpus name and a
    text prefix match in the harness — and it is why a corpus with a
    different benchmark CLI shape could not be driven at all.  The contract
    is now DATA the corpus declares (verification_plan.json).

    Scoped to the benchmark contract (bench.py + bench_suite.py): that is
    where this class of defect lives and where a new instance would appear.
    Two other edd modules name corpora in code (gitguard's CRITICAL_PATHS,
    error_to_test_mods' NASTRAN source guards).  Those are the same class in
    other subsystems and are tracked separately — widening this guard to
    rglob('*.py') would fail on pre-existing debt unrelated to the benchmark
    path rather than on a regression here.
    """
    import re
    from pathlib import Path as _P
    edd = _P(__file__).resolve().parents[1] / 'edd'
    # Corpus name fragments: the directory/config stem vocabulary.
    bad = re.compile(r'mystran|nastran|lapack', re.IGNORECASE)
    offenders = []
    for src in [edd / 'bench.py', edd / 'bench_suite.py']:
        for value, lineno in _code_strings(src):
            if bad.search(value):
                offenders.append(f'{src.relative_to(edd.parent)}:{lineno}  {value!r}')
    assert not offenders, (
        "the benchmark contract names a corpus in its code — corpus "
        "specifics belong in the corpus's own plan (verification_plan.json), "
        "never in the generic flow:\n" + "\n".join(offenders))


def test_the_old_hook_module_is_gone():
    """``bench_hooks`` was the harness IMPORTING a corpus's Python on every
    run to ask four questions.  The answers are data now, and a module that
    creeps back is the mechanism regressing."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    assert not (root / 'edd' / 'bench_hooks.py').exists(), \
        'the harness must not import a corpus to ask how to verify it'


def test_every_shipped_corpus_builds_from_its_protocol():
    """Derived over the configs on disk, not a hand-kept list of names.

    A new corpus config is covered the moment it is added.  Each shipped
    config must declare a ``protocol`` (the only way a corpus is built now)
    that is actually there, and the builder the seam hands back must export
    every :data:`BUILDER_CONTRACT` name.
    """
    import json as _json
    from edd import config as cfg_mod
    from edd.builder_seam import builder_for
    root = Path(__file__).resolve().parents[2]
    configs = sorted(root.glob('f2c_*.json'))
    assert len(configs) >= 3, (
        f"found only {len(configs)} corpus configs — the discovery is broken")
    problems = []
    for c in configs:
        cfg = _json.loads(c.read_text())
        if not cfg.get('protocol'):
            problems.append(f'{c.name}: declares no protocol')
            continue
        cfg['_config_dir'] = root
        if not (root / cfg['protocol']).exists():
            problems.append(f"{c.name}: protocol {cfg['protocol']} is not there")
            continue
        b = builder_for(cfg, target_dir=root / 'build_probe')
        missing = [n for n in cfg_mod.BUILDER_CONTRACT if not hasattr(b, n)]
        if missing:
            problems.append(f'{c.name}: the generic builder is missing {missing}')
    assert not problems, (
        "a shipped corpus does not satisfy the builder contract:\n"
        + "\n".join(problems))
