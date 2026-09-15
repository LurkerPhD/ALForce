"""EDD orders stems the way find_bad_apples does: dependency LAYERS first,
then source line count ascending inside a layer.

`find_bad_apples` has always scheduled from `deps.conversion_layers()` plus a
per-layer line-count sort (`bisect_mods._build_layer_queue`).  `edd_loop` used
the flat `deps.order` topological sequence instead, so it had neither the
layer boundary nor the smallest-first order — a producer could sit next to a
consumer that still blocked it, and a large file could be converted before
every small one in its layer.

These tests pin the ORDER itself, at the two places that decide it:

  * `dependency.layered_groups` — the shared order (layer, then line count)
  * `decision.unconvertible_producers` — what happens to a producer whose
    consumers can never all PASS

They are written against the root (the order and the marking rule), not
against a downstream symptom, so they fail on the real defect.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import decision  # noqa: E402
from edd import dependency  # noqa: E402
from edd import state as st  # noqa: E402


# ── fixtures (same shape as test_dependency.py) ───────────────
def _write_parse(tmp_path, files):
    cpp = tmp_path / 'cpp_candidates'
    work = cpp / '.f2c_work'
    work.mkdir(parents=True, exist_ok=True)
    (work / 'parse.json').write_text(json.dumps({'files': files}))
    return cpp


def _file(source_path, module_name=None, uses=()):
    units = []
    if module_name:
        units.append({'__type__': 'Module', 'name': module_name, 'body': []})
    body = [{'__type__': 'UseStmt', 'module_name': use} for use in uses]
    if body:
        units.append({'__type__': 'Subroutine', 'name': 's', 'body': body})
    return {'source_path': source_path, 'units': units}


def _flat(deps, stems=None, counts=None):
    """The order edd now schedules in: layers in order, line count inside."""
    return [k for _layer, keys in dependency.layered_groups(deps, stems, counts)
            for k in keys]


# ── 1. layer dominates line count ─────────────────────────────
def test_layer_order_dominates_line_count(tmp_path):
    """A big consumer in layer 0 still precedes a small producer in layer 1.

    This is the whole point of layering: the producer's module is only
    replaceable once its consumers are done, so file size must not pull it
    forward.
    """
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'big.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'tiny.f90'), module_name='B'),
    ])
    status = {'consumer/big.f': 'TODO', 'producer/tiny.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    # The consumer is 500 lines, the producer 1 — size must lose to layer.
    counts = {'consumer/big.f': 500, 'producer/tiny.f90': 1}
    assert _flat(deps, None, counts) == ['consumer/big.f', 'producer/tiny.f90']


# ── 2. line count ascending inside a layer ────────────────────
def test_within_layer_sorted_by_line_count_ascending(tmp_path):
    """Same layer → smallest source first (find's cheapest-first rule)."""
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'a' / 'big.f')),
        _file(str(tmp_path / 'b' / 'small.f')),
        _file(str(tmp_path / 'c' / 'mid.f')),
    ])
    status = {'a/big.f': 'TODO', 'b/small.f': 'TODO', 'c/mid.f': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    counts = {'a/big.f': 300, 'b/small.f': 10, 'c/mid.f': 90}
    assert _flat(deps, None, counts) == ['b/small.f', 'c/mid.f', 'a/big.f']


def test_missing_line_count_sorts_first(tmp_path):
    """A stem with no recorded count falls back to 0, as find does."""
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'a' / 'known.f')),
        _file(str(tmp_path / 'b' / 'unknown.f')),
    ])
    status = {'a/known.f': 'TODO', 'b/unknown.f': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    assert _flat(deps, None, {'a/known.f': 50}) == [
        'b/unknown.f', 'a/known.f']


def test_stems_filter_narrows_without_reordering(tmp_path):
    """The optional *stems* filter keeps the order, dropping non-members."""
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'a' / 'one.f')),
        _file(str(tmp_path / 'b' / 'two.f')),
    ])
    status = {'a/one.f': 'TODO', 'b/two.f': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    counts = {'a/one.f': 10, 'b/two.f': 20}
    assert _flat(deps, {'b/two.f'}, counts) == ['b/two.f']


# ── 3. a blocked producer is skipped, not chosen ──────────────
def test_select_skips_blocked_producer(tmp_path):
    """With layered ordering, the ready consumer is picked over the blocked
    producer even though the producer sorts first by line count."""
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
    ])
    status = {'consumer/a.f': 'TODO', 'producer/b.f90': 'TODO'}
    deps = dependency.build_index(cpp, status, [], {})
    order = _flat(deps, None, {'consumer/a.f': 100, 'producer/b.f90': 1})
    assert decision.select_next_stem(status, order, deps) == 'consumer/a.f'


# ── 4/5/6. the exit-time marking rule ─────────────────────────
def _producer_fixture(tmp_path, consumer_state):
    cpp = _write_parse(tmp_path, [
        _file(str(tmp_path / 'consumer' / 'a.f'), uses=['B']),
        _file(str(tmp_path / 'producer' / 'b.f90'), module_name='B'),
    ])
    status = {'consumer/a.f': consumer_state, 'producer/b.f90': st.STATE_TODO}
    deps = dependency.build_index(cpp, status, [], {})
    return status, deps


def test_producer_marked_when_consumers_settled_and_failed(tmp_path):
    """ALL consumers terminal and not all PASS → the producer can never
    convert.  It is recorded as F2C_FAIL (find's bad-apple state)."""
    status, deps = _producer_fixture(tmp_path, st.STATE_DIFF)
    marked = decision.unconvertible_producers(status, deps)
    assert marked == ['producer/b.f90']
    assert status['producer/b.f90'] == st.STATE_F2C_FAIL


def test_producer_not_marked_while_consumer_is_todo(tmp_path):
    """A consumer that is merely NOT DONE YET must not condemn its producer.

    This is the regression that matters: edd re-scans from the top every
    iteration, so a consumer sitting in TODO/WIP is the normal mid-flight
    state of a chain that is working fine.
    """
    for pending in (st.STATE_TODO, st.STATE_WIP):
        case = tmp_path / f'case_{pending}'
        case.mkdir()
        status, deps = _producer_fixture(case, pending)
        assert decision.unconvertible_producers(status, deps) == [], (
            f'consumer={pending} is not settled — the producer must wait')
        assert status['producer/b.f90'] == st.STATE_TODO


def test_producer_not_marked_when_all_consumers_pass(tmp_path):
    """All consumers PASS → the producer is READY, not unconvertible."""
    status, deps = _producer_fixture(tmp_path, st.STATE_PASS)
    assert decision.unconvertible_producers(status, deps) == []
    assert status['producer/b.f90'] == st.STATE_TODO


def test_non_producer_is_never_marked(tmp_path):
    """A stem that defines no module has no consumers — never unconvertible."""
    cpp = _write_parse(tmp_path, [_file(str(tmp_path / 'plain' / 'a.f'))])
    status = {'plain/a.f': st.STATE_TODO}
    deps = dependency.build_index(cpp, status, [], {})
    assert decision.unconvertible_producers(status, deps) == []
    assert status['plain/a.f'] == st.STATE_TODO


def test_marking_is_idempotent(tmp_path):
    """A second pass finds nothing left to mark (the state changed)."""
    status, deps = _producer_fixture(tmp_path, st.STATE_DIFF)
    assert decision.unconvertible_producers(status, deps) == [
        'producer/b.f90']
    assert decision.unconvertible_producers(status, deps) == []
