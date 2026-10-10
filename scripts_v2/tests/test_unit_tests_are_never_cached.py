"""A unit test is NEVER cached — no fingerprint, and no reuse across runs.

A pytest-kind verdict is a statement about ``src/`` *right now*: it is pure
Python, it has no generated artifacts to fingerprint, and re-running a pytest
file is cheap.  Caching it bought nothing and cost a class of defect — the
writer and the loader resolved the fingerprint through two different functions
(``find_source`` vs ``pytest_test_file``), so the cache never hit for the
pytest kind: 0/156 hits, 146 pytest processes on every ``test.py run``
(measured 109s of a 131s run with no code change).

The rule is therefore not "make the two resolvers agree" but "the pytest kind
has no fingerprint at all".  These tests pin that: no fingerprint is produced,
nothing is written to the yaml, any held-over entry is dropped, and ``run_all``
always executes the test rather than consulting a cache.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import yaml  # noqa: E402
from edd import runner  # noqa: E402


def test_a_pytest_kind_produces_no_fingerprint(monkeypatch):
    """``_fingerprint`` returns a falsy value for a pytest kind — there is no
    fact about a ``.py`` test worth holding over a run."""
    monkeypatch.setattr(runner, 'classify_test', lambda t: runner.KIND_UNIT)
    assert not runner._fingerprint('some_unit_test', 'gfortran', False), (
        'a pytest-kind test must have NO fingerprint')


def test_the_cache_helpers_for_unit_are_gone():
    """The loader and its resolver were the second resolver.  A regression that
    reintroduces either re-opens the two-resolver defect."""
    for name in ('_load_cached_unit', '_unit_fingerprint'):
        assert not hasattr(runner, name), (
            f'{name} is back — a pytest test must not be cached')


def test_save_results_writes_no_unit_entry(tmp_path, monkeypatch):
    """A unit PASS never lands in the yaml — and a held-over entry is dropped,
    so the store self-heals instead of carrying a dead ``i4_pytest`` key."""
    yp = tmp_path / '0_fingerprints.yaml'
    monkeypatch.setattr(runner, 'RESULTS_YAML', yp)
    monkeypatch.setattr(runner, 'classify_test', lambda t: runner.KIND_UNIT)
    yp.write_text(yaml.safe_dump({'u': {'i4_pytest': 'stale'}}))

    runner.save_results([runner.RunResult('u', 'pytest', False, runner.PASS)])

    data = yaml.safe_load(yp.read_text()) or {}
    assert not data.get('u'), (
        f'a unit test was cached: {data.get("u")!r}')


def test_run_all_always_executes_a_unit_test(monkeypatch):
    """``run_all`` runs the pytest file every time — it never consults a cache
    for a unit test.  A reuse path would be a held-over result, not a run."""
    ran = []
    monkeypatch.setattr(runner, 'classify_test', lambda t: runner.KIND_UNIT)
    monkeypatch.setattr(runner, '_run_unit_test',
                        lambda name, **kw: ran.append(name) or
                        runner.RunResult(name, 'pytest', False, runner.PASS))

    runner.run_all(['the_unit_test'], fc='gfortran', int8=4)

    assert ran == ['the_unit_test'], (
        f'run_all did not execute the unit test: ran={ran}')
