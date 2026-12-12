"""Module framework: action/check modules + flow composition.

A flow is a list of module names (plus Loop/Branch nodes).  Every action
and every check is a registered module; flows are just different
orderings/groupings of the same modules — swap modules to change a flow.

Signals (module return values):
    'next'   — continue to the next module in the flow
    'abort'  — flow failed, stop with non-zero exit
    'exit'   — flow finished normally, stop with zero exit
    'retry'  — restart the current Loop body (used by checks that want a
               bounded retry; Loop enforces the attempt budget)
    'agent_failed' — an agent preflight or invocation failed; the
               WHOLE flow must stop without retrying, re-dispatching, or
               recording a giveup.  Mapped by every CLI to AGENT_EXIT_CODE.

Flow nodes:
    Loop(cond, body, max_iter=None)   — repeat body while cond(ctx) is
                                        true; 'retry' restarts the body
                                        without re-checking cond
    Branch(selector, cases, default)  — pick a sub-flow by selector(ctx)
"""


from alcorpora.verify import log


from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

NEXT = 'next'
ABORT = 'abort'
EXIT = 'exit'
RETRY = 'retry'
# Dedicated, terminal stop for an agent call failure.  Distinct
# from ABORT (a flow failure) and EXIT (normal early stop) so every wrapper
# can map it to a recognisable non-zero status that must never be turned into
# a RETRY, a 'giveup', or a skip.  Process exit code is AGENT_EXIT_CODE.
AGENT_FAILED = 'agent_failed'
AGENT_EXIT_CODE = 75  # EX_TEMPFAIL; no other exit code in this repo uses 75
# A requested cooperative stop, not success, failure or an agent error.
PAUSED = 'paused'
PAUSE_EXIT_CODE = 76


@dataclass
class FlowCtx:
    """Lightweight shared context for flow execution (tdd, bisect, ...).

    Fields are written by modules as the flow progresses; flows that need
    more structure (edd) use their own context object — modules only touch
    the attributes they declare in ``requires``/``produces``.
    """
    args: Any = None
    root: Path = None
    todo_path: Path = None
    entry: Any = None            # current todo_v2 entry
    entries: list = field(default_factory=list)
    report: dict | None = None   # last validated agent report
    head_before: str = ''        # HEAD before the agent ran
    loop_limit: tuple | None = None


@dataclass
class Mod:
    name: str
    desc: str
    run: Callable[[Any], str]           # run(ctx) -> signal
    requires: tuple[str, ...] = ()
    produces: tuple[str, ...] = ()


@dataclass
class Loop:
    name: str
    body: list
    cond: Callable[[Any], bool] = lambda ctx: True
    max_iter: int | None = None         # None = unbounded
    attempts: int = 0


@dataclass
class Branch:
    name: str
    cases: dict[str, list]
    selector: Callable[[Any], str] = lambda ctx: 'default'
    default: str = 'default'


MODULES: dict[str, Mod] = {}


def register(mod_or_fn):
    """Register a module.  Accepts a Mod instance or a plain function
    ``def name(ctx) -> signal`` (docstring becomes the description)."""
    if isinstance(mod_or_fn, Mod):
        MODULES[mod_or_fn.name] = mod_or_fn
        return mod_or_fn
    name = mod_or_fn.__name__
    MODULES[name] = Mod(name=name, desc=mod_or_fn.__doc__ or '',
                        run=mod_or_fn)
    return mod_or_fn


def flow_desc(flow: list) -> str:
    """One-line human-readable description of a flow."""
    parts = []
    for item in flow:
        if isinstance(item, Loop):
            parts.append(f"loop[{item.name}:{len(item.body)}]")
        elif isinstance(item, Branch):
            parts.append(f"branch[{item.name}]")
        elif isinstance(item, dict) and 'loop' in item:
            parts.append(f"loop[{item['loop']}:{len(item['body'])}]")
        elif isinstance(item, dict) and 'branch' in item:
            parts.append(f"branch[{item['branch']}]")
        else:
            parts.append(item)
    return ' → '.join(parts)


def run_flow(ctx, flow: list) -> str:
    """Execute a flow; returns the final signal ('exit'/'abort').

    LEGACY TEST-ONLY HELPER (P8): all production CLIs (``edd_loop.py``,
    ``tdd_loop.py``, ``find_bad_apples.py``, ``alforce_cli.py``) drive
    Temporal workflows under ``scripts_v2/orch/``.  Retained so existing
    business-module tests can exercise composed module lists directly.

    Flow items may be module names (str), Loop/Branch instances, or dicts
    {'loop': name, 'cond': fn, 'max_iter': n, 'body': [...]} /
    {'branch': name, 'selector': fn, 'cases': {...}}.
    """
    for item in flow:
        sig = _run_item(ctx, item)
        if sig == NEXT:
            continue
        return sig
    return NEXT


def _run_item(ctx, item) -> str:
    if isinstance(item, Loop):
        return _run_loop(ctx, item)
    if isinstance(item, Branch):
        return _run_branch(ctx, item)
    if isinstance(item, dict):
        if 'loop' in item:
            return _run_loop(ctx, Loop(
                name=item['loop'], body=item['body'],
                cond=item.get('cond', lambda c: True),
                max_iter=item.get('max_iter')))
        if 'branch' in item:
            return _run_branch(ctx, Branch(
                name=item['branch'], cases=item['cases'],
                selector=item.get('selector', lambda c: 'default'),
                default=item.get('default', 'default')))
        raise KeyError(f"unknown flow item dict: {sorted(item)}")
    mod = MODULES[item]
    return mod.run(ctx)


def _run_branch(ctx, branch: Branch) -> str:
    case = branch.selector(ctx)
    body = branch.cases.get(case, branch.cases.get(branch.default))
    if body is None:
        raise KeyError(f"branch '{branch.name}': no case for selector "
                       f"result {case!r}")
    return run_flow(ctx, body)


def _run_loop(ctx, loop: Loop) -> str:
    """Execute a Loop body until cond(ctx) is false.

    'retry' from a body module restarts the body without re-checking cond.
    When max_iter is hit the loop gives up gracefully: prints a warning,
    records ``ctx.loop_limit = (name, attempts)`` and returns NEXT so the
    outer flow can react (e.g. mark the entry skip).
    """
    loop.attempts = 0
    while True:
        if not loop.cond(ctx):
            return NEXT
        loop.attempts += 1
        if loop.max_iter is not None and loop.attempts > loop.max_iter:
            log.raw(f"    loop [{loop.name}] exceeded max_iter="
                  f"{loop.max_iter} — giving up this loop")
            try:
                ctx.loop_limit = (loop.name, loop.attempts)
            except Exception:
                pass
            return NEXT
        sig = run_flow(ctx, loop.body)
        if sig == RETRY:
            continue  # restart body without re-checking cond
        if sig == NEXT:
            continue  # body completed — re-check cond and loop again
        return sig
