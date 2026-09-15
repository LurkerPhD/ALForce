"""Tests for config loading and bench helpers (edd/config.py, edd/bench.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import bench  # noqa: E402
from edd import bench_hooks  # noqa: E402
from edd import config as cfg  # noqa: E402


# ── load_config ───────────────────────────────────────────────
def test_load_config_missing_file():
    with pytest.raises(SystemExit):
        cfg.load_config(Path('/nonexistent/config.json'))


def test_load_config_minimal(tmp_path):
    p = tmp_path / 'c.json'
    p.write_text('{"target_dir": "/tmp/x", "build_script": "b.py"}')
    c = cfg.load_config(p)
    assert c['target_dir'] == Path('/tmp/x')
    assert c['build_script'] == 'b.py'   # kept as str (resolved later)
    assert c['_config_dir'] == tmp_path.resolve()
    # defaults filled
    assert c.get('source_dirs') == []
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


def test_origin_ready():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = Path(d)
        assert not bench.origin_ready(p)
        sub = p / 'D11-01-1A'
        sub.mkdir(parents=True)
        (sub / 'D11-01-1A.out').write_text('{}')
        assert bench.origin_ready(p)


def test_save_origin(tmp_path):
    results = tmp_path / 'results'
    (results / 'D11-01-1A').mkdir(parents=True)
    (results / 'D11-01-1A' / 'D11-01-1A.out').write_text('{}')
    (results / 'D11-01-1A' / 'golden.out').write_text('{}')  # skipped
    origin = tmp_path / 'origin'
    n = bench.save_origin(results, origin)
    assert n == 1
    assert (origin / 'D11-01-1A' / 'D11-01-1A.out').exists()
    assert not (origin / 'D11-01-1A' / 'golden.out').exists()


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
    is now a hook the corpus injects (edd/bench_hooks.py).

    Scoped to the benchmark contract (bench.py + bench_hooks.py): that is
    where this class of defect lives and where a new instance would appear.
    Three other edd modules name corpora in code (config.import_builder's
    BINARY_NAME fallback, gitguard's CRITICAL_PATHS, error_to_test_mods'
    NASTRAN source guards).  Those are the same class in other subsystems and
    are tracked separately — widening this guard to rglob('*.py') would fail
    on pre-existing debt unrelated to the benchmark path rather than on a
    regression here.
    """
    import re
    from pathlib import Path as _P
    edd = _P(__file__).resolve().parents[1] / 'edd'
    # Corpus name fragments: the directory/config stem vocabulary.
    bad = re.compile(r'mystran|nastran|lapack', re.IGNORECASE)
    offenders = []
    for src in [edd / 'bench.py', edd / 'bench_hooks.py']:
        for value, lineno in _code_strings(src):
            if bad.search(value):
                offenders.append(f'{src.relative_to(edd.parent)}:{lineno}  {value!r}')
    assert not offenders, (
        "the benchmark contract names a corpus in its code — corpus "
        "specifics belong in the corpus's own hooks (edd/bench_hooks.py), "
        "never in the generic flow:\n" + "\n".join(offenders))


def test_bench_hooks_default_is_the_convention_shape():
    """Sanity: with no corpus module, the defaults still form a full argv."""
    hooks = bench_hooks.resolve({})
    env = bench_hooks.BenchEnv(exe=Path('/b/bin/x'), build_dir=Path('/b'),
                               origin_dir=Path('/b/origin'),
                               results_dir=Path('/b/results'),
                               timeout=10, keep_going=True, ok=True)
    argv = hooks.argv(env)
    assert argv[0] == '-x' and '/b/bin/x' in argv
    assert '--baseline' in argv and '-k' in argv
    assert hooks.parse_cpu('Total CPU time: 1.500s') == 1.5
    assert hooks.parse_cpu('Benchmark Total CPU time: 2.500s') == 2.5
    assert hooks.parse_cpu('nothing here') is None


# ── the builder contract is enforced, not defaulted ───────────
def test_import_builder_requires_the_full_contract(tmp_path, monkeypatch):
    """A corpus module missing a contract name fails here, by name.

    It must NOT inherit a default.  The loader used to default a missing
    BINARY_NAME to 'nastran' — one corpus's name inside the generic loader,
    so a new corpus that forgot to declare its binary inherited NASTRAN's and
    surfaced much later as a confusing wrong-file error.
    """
    from edd import config as cfg_mod
    mod = tmp_path / 'build_partial.py'
    mod.write_text('BINARY_NAME = "x"\n'
                   'def _get_flags(mode): return ("-O2", "-O2")\n')
    with pytest.raises(SystemExit):
        cfg_mod.import_builder({'_config_dir': tmp_path,
                                'build_script': str(mod)})


def test_import_builder_accepts_a_complete_contract(tmp_path):
    from edd import config as cfg_mod
    mod = tmp_path / 'build_full.py'
    # Every contract name, spelled exactly as the contract lists them, so a
    # new contract entry fails here rather than in a corpus.
    body = ['BINARY_NAME = "x"',
            'def _get_flags(mode): return ("-O2", "-O2")',
            'def _setup_build_dir(d, cpp_candidates_dir=None): pass',
            'def _build_fort(d, jobs, fflags, clean=False): return True, ""',
            'def _build_mixed(d, s, jobs, f, c, clean=False, incremental=False,'
            ' cpp_candidates_dir=None): return True, ""',
            'def _regenerate_makefiles(d, converted, fflags=None): pass',
            'def _stem_compiled_as_cpp(d, stem, cpp_candidates=None):'
            ' return True']
    missing = [n for n in cfg_mod.BUILDER_CONTRACT
               if not any(line.startswith(f'def {n}(') or
                          line.startswith(f'{n} =') for line in body)]
    assert not missing, f'the fixture below omits contract names: {missing}'
    mod.write_text('\n'.join(body) + '\n')
    got = cfg_mod.import_builder({'_config_dir': tmp_path,
                                 'build_script': str(mod)})
    assert got.BINARY_NAME == 'x'


def test_every_shipped_corpus_satisfies_the_builder_contract():
    """Derived over the configs on disk, not a hand-kept list of names.

    A new corpus config is covered the moment it is added.
    """
    import json as _json
    from edd import config as cfg_mod
    root = Path(__file__).resolve().parents[2]
    configs = sorted(root.glob('f2c_*.json'))
    assert len(configs) >= 3, (
        f"found only {len(configs)} corpus configs — the discovery is broken")
    problems = []
    for c in configs:
        cfg = _json.loads(c.read_text())
        if not cfg.get('build_script'):
            continue
        cfg['_config_dir'] = root
        try:
            mod = cfg_mod.import_builder(cfg)
        except SystemExit:
            problems.append(f'{c.name}: import_builder rejected the module')
            continue
        missing = [n for n in cfg_mod.BUILDER_CONTRACT if not hasattr(mod, n)]
        if missing:
            problems.append(f'{c.name}: {mod.__name__} missing {missing}')
    assert not problems, (
        "a shipped corpus does not satisfy the builder contract:\n"
        + "\n".join(problems))
