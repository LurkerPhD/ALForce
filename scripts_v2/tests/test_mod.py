"""Tests for the flow executor (edd/mod.py): signals, Loop, Branch,
dict-form flows, registry."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from edd import mod  # noqa: E402


# helper modules (registered once, unique names)
@mod.register
def t_inc(ctx):
    ctx.n += 1
    return mod.NEXT


@mod.register
def t_maybe_retry(ctx):
    ctx.n += 1
    return mod.RETRY if ctx.n < 2 else mod.NEXT


@mod.register
def t_a(ctx):
    return mod.NEXT


@mod.register
def t_b(ctx):
    return mod.NEXT


@mod.register
def t_c(ctx):
    return mod.NEXT


@mod.register
def t_ok1(ctx):
    return mod.NEXT


@mod.register
def t_stop(ctx):
    return mod.ABORT


@mod.register
def t_never(ctx):
    return mod.NEXT


@mod.register
def t_ok2(ctx):
    return mod.NEXT


@mod.register
def t_end(ctx):
    return mod.EXIT


class _Ctx:
    def __init__(self):
        self.n = 0
        self.calls = []
        self.loop_limit = None


def test_register_function_form():
    # use a unique name and clean up after ourselves — never clear the
    # shared registry (other test modules rely on it)
    name = 't_reg_uniq'
    fn = lambda ctx: mod.NEXT  # noqa: E731
    fn.__name__ = name
    mod.register(fn)
    assert mod.MODULES[name].name == name
    assert mod.MODULES[name].desc == ''
    del mod.MODULES[name]


def test_run_flow_next_chain():
    ctx = _Ctx()
    flow = ['t_a', 't_b', 't_c']
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.calls == []


def test_run_flow_abort_stops():
    ctx = _Ctx()
    assert mod.run_flow(ctx, ['t_ok1', 't_stop', 't_never']) == mod.ABORT


def test_run_flow_exit():
    ctx = _Ctx()
    assert mod.run_flow(ctx, ['t_ok2', 't_end']) == mod.EXIT


def test_loop_cond_false_skips():
    ctx = _Ctx()
    flow = [{'loop': 'l', 'cond': lambda c: False, 'body': ['t_inc']}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 0


def test_loop_iterates_until_cond_false():
    ctx = _Ctx()
    flow = [{'loop': 'l', 'cond': lambda c: c.n < 3, 'body': ['t_inc']}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 3


def test_loop_retry_restarts_body():
    ctx = _Ctx()
    flow = [{'loop': 'l', 'cond': lambda c: c.n < 2,
             'body': ['t_maybe_retry']}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 2


def test_loop_max_iter_gives_up_gracefully():
    ctx = _Ctx()
    flow = [{'loop': 'l', 'cond': lambda c: True, 'max_iter': 3,
             'body': ['t_inc']}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 3


def test_branch_selects_case():
    ctx = _Ctx()
    flow = [{'branch': 'b',
             'selector': lambda c: 'unit',
             'cases': {'unit': ['t_inc'], 'default': []}}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 1


def test_branch_default_case():
    ctx = _Ctx()
    flow = [{'branch': 'b',
             'selector': lambda c: 'other',
             'cases': {'unit': [], 'default': ['t_inc']}}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 1


def test_branch_unknown_case_raises():
    ctx = _Ctx()
    flow = [{'branch': 'b',
             'selector': lambda c: 'nope',
             'cases': {'unit': []}}]
    with pytest.raises(KeyError):
        mod.run_flow(ctx, flow)


def test_nested_loop_branch():
    ctx = _Ctx()
    flow = [{'loop': 'outer', 'cond': lambda c: c.n < 4, 'body': [
        {'branch': 'b', 'selector': lambda c: 'inc',
         'cases': {'inc': ['t_inc'], 'default': []}}]}]
    assert mod.run_flow(ctx, flow) == mod.NEXT
    assert ctx.n == 4


def test_unknown_module_raises():
    with pytest.raises(KeyError):
        mod.run_flow(_Ctx(), ['no_such_module'])


def test_flow_desc_smoke():
    d = mod.flow_desc(['a', {'loop': 'l', 'body': ['b']},
                       {'branch': 'br', 'cases': {}}])
    assert 'a' in d and 'loop[l' in d and 'branch[br]' in d
