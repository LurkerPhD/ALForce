"""A pytest-kind test's fingerprint must come from ONE resolver, on both sides.

``save_results`` fingerprints each PASS with ``_fingerprint()``; the loader
(``_load_cached_unit``) compares the stored value against ``_unit_fingerprint()``.
Those two must be the same function of the same fact, or the cache can never
hit and every run re-executes pytest.  It did not: ``_fingerprint`` routed
every pytest kind through ``find_source()`` -- the FORTRAN source -- which is
``None`` for a ``.py`` test, so ``_src_dependent_fingerprint([])`` stored an
EMPTY content hash ``'|<src-mtime>'``, while the loader hashed the ``.py`` and
produced ``'<md5>|<src-mtime>'``.  The two never matched: 0/146 unit cache
hits, 146 pytest processes per run (measured 109s of a 131s ``test.py run``).

The test is written against the ROUTING, not ``discover_tests()``: a verdict
that depends on the ambient test tree is order-sensitive, and a cache test
that fails because an unrelated test polluted a module global is not pinning
the defect it names.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import runner  # noqa: E402


def test_a_pytest_kind_fingerprints_through_the_unit_resolver(monkeypatch):
    """``_fingerprint`` must route a pytest kind through ``_unit_fingerprint``
    -- the SAME resolver the loader uses -- and NOT through the Fortran-source
    resolver (``find_source``/``_src_dependent_fingerprint``), which yields an
    empty content hash for a ``.py`` test and can never match the loader."""
    seen = []
    monkeypatch.setattr(runner, 'classify_test', lambda t: runner.KIND_UNIT)
    monkeypatch.setattr(runner, '_unit_fingerprint',
                        lambda t: seen.append(('unit', t)) or 'UNIT')
    monkeypatch.setattr(runner, '_src_dependent_fingerprint',
                        lambda s: seen.append(('src', s)) or 'SRC')
    monkeypatch.setattr(runner, 'find_source',
                        lambda t: seen.append(('find', t)) or None)

    got = runner._fingerprint('some_unit_test', 'gfortran', False)

    assert got == 'UNIT', (
        f'a pytest-kind test fingerprinted as {got!r}; it must go through '
        f'_unit_fingerprint (the loader\'s resolver).  Resolved via: {seen}')
    assert ('unit', 'some_unit_test') in seen


def test_the_src_resolver_still_serves_a_codegen_check(monkeypatch):
    """The pytest branch must not swallow a non-pytest kind: a codegen_check
    still fingerprints its ``.f`` source, not the pytest file."""
    monkeypatch.setattr(runner, 'classify_test',
                        lambda t: runner.KIND_CODEGEN_CHECK)
    monkeypatch.setattr(runner, '_unit_fingerprint', lambda t: 'UNIT')
    monkeypatch.setattr(runner, 'find_source', lambda t: Path('x.f'))
    monkeypatch.setattr(runner, '_src_dependent_fingerprint', lambda s: 'SRC')

    assert runner._fingerprint('t', 'gfortran', False) == 'SRC'
