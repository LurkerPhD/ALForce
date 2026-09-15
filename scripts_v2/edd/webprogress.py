"""Shared web-progress artifacts for the two scheduling flows.

``edd_loop`` and ``find_bad_apples`` differ in ONE thing: how they choose the
next stem to convert (one at a time vs. layered bisection of batches).  The
progress page they publish is the same page, so its artifacts live here
rather than in either flow.

NOTE the name: ``edd.progress`` is the live TEST-progress display (the
runner's phase/result lines) and predates this module.  This one is the
browser page, hence ``webprogress``.

Four files land in ``ctx.target_dir``:

``progress_graph.json``   the static MODULE/USE graph — layers, producers,
                          consumer→producer edges.
``progress_events.jsonl`` an append-only event stream (one JSON object per
                          line).  Truncated once at run start.
``progress_ckpt.json``    the flow's own clean/bad/suspect snapshot, which is
                          what the page's counters read.
``progress.html``         a copy of ``static/progress.html``.

The page is served from the target directory (see ``scripts_v2/bisect_web.py``
for the server), so the names must be plain and relative.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

from . import log

# Artifact names.  Deliberately neutral: both flows write the same files into
# the same target directory, and the page fetches them by these names.
EVENTS_NAME = 'progress_events.jsonl'
GRAPH_NAME = 'progress_graph.json'
CKPT_NAME = 'progress_ckpt.json'
HTML_NAME = 'progress.html'
HTML_SRC = Path(__file__).resolve().parent / 'static' / HTML_NAME


def mode_label(ctx) -> str:
    """How the page labels this run: the pure-C++ probe, or a targeted run."""
    return 'all_cpp' if getattr(ctx.args, 'all_cpp', False) else 'target'


# ── event stream ──────────────────────────────────────────────
def emit_event(ctx, event: Dict[str, Any]) -> None:
    """Append one JSON event to the stream (append-only).

    Stamps a wall-clock ``ts`` for a human reading the file; the page does
    not use it.  The caller owns every other field — in particular ``seq`` on
    ``batch`` events, which the page uses as a Map key and therefore requires
    to be unique and non-null.
    """
    event['ts'] = log.now_str()
    with (ctx.target_dir / EVENTS_NAME).open('a', encoding='utf-8') as fh:
        fh.write(json.dumps(event) + '\n')


def init_events(ctx, suspect: Iterable[str] = (),
                clean: Iterable[str] = (), bad: Iterable[str] = ()) -> None:
    """Truncate the stream and write the opening snapshot.

    DESTRUCTIVE by design: it resets the event file, so it runs exactly once
    per run — from :func:`publish_web` at start (or on ``--resume``).  A flow
    that called it per stem would erase its own history.

    The three sets are the run's SCOPE, not its results: the page paints a
    stem it was told about in the layer grid and greys out one it was not.
    Each flow passes what it knows — the bisect its suspect/clean/bad sets,
    the EDD loop its PASS / F2C_FAIL / everything-else partition.
    """
    (ctx.target_dir / EVENTS_NAME).write_text('')
    emit_event(ctx, {
        'type': 'init',
        'total': len(ctx.stem_status),
        'mode': mode_label(ctx),
        'suspect': sorted(suspect),
        'clean': sorted(clean),
        'bad': sorted(bad),
    })


def next_seq(ctx) -> int:
    """A monotonic event sequence number, unique within the run.

    The page keys its tree by ``seq`` (``nodes.set(b.seq, node)``), so two
    events sharing one collapse into a single node and the earlier is lost.
    The counter lives on ctx; both flows call this from one process.
    """
    seq = int(getattr(ctx, 'webprogress_seq', 0)) + 1
    ctx.webprogress_seq = seq
    return seq


def batch_event(ctx, stems: Iterable[str], outcome: str,
                layer: Optional[int] = None, level: int = 0,
                parent: Optional[int] = None, **extra) -> Dict[str, Any]:
    """Build a ``batch`` event — the shape the page's tree renders.

    *stems* may hold one key (the EDD loop, which converts one at a time) or
    many (a bisect batch); the page handles ``stems.length == 1`` as a
    first-class case, so a single stem is not a special form.

    *outcome* drives the tree tag: ``clean`` → PASS, ``bad`` → BAD,
    ``split`` → FAIL.  Any other value renders with an empty tag (cosmetic
    only), so a flow may add outcomes without breaking the page.

    *parent* must name the ``seq`` of an event ALREADY in the stream — the
    page promotes a child whose parent it has not seen to a root node.
    """
    event: Dict[str, Any] = {
        'type': 'batch',
        'seq': next_seq(ctx),
        'layer': layer,
        'level': level,
        'parent': parent,
        'stems': sorted(stems),
        'outcome': outcome,
    }
    event.update(extra)
    return event


# ── static artifacts ──────────────────────────────────────────
def write_graph(ctx) -> None:
    """Write the MODULE/USE graph the page draws its layer grid from.

    Reads only ``ctx.deps`` + ``ctx.stem_status``, so it is flow-agnostic.
    ``ctx.deps`` must be populated (both flows build it during setup); a run
    that skipped that gets an AttributeError here rather than a half-page.
    """
    _, groups = ctx.deps.conversion_layers()
    edges = []
    for consumer, used in ctx.deps.module_uses.items():
        for module_name in used:
            producer = ctx.deps.module_to_stem.get(module_name)
            if producer is not None and producer != consumer:
                edges.append([consumer, producer])
    graph = {
        'total': len(ctx.stem_status),
        'mode': mode_label(ctx),
        'layers': groups,
        'producers': {k: sorted(v) for k, v in ctx.deps.module_defs.items()},
        'edges': edges,
    }
    (ctx.target_dir / GRAPH_NAME).write_text(json.dumps(graph, indent=2))


def write_ckpt(ctx, clean: Iterable[str], suspect: Iterable[str],
               bad: Iterable[str], **extra) -> None:
    """Write the snapshot the page's counters read.

    The page tolerates this file being absent, but then every counter reads
    0 and the grid paints uniformly — so a flow that wants a meaningful page
    writes it.  Callers may add their own keys via *extra*; the three sets are
    the contract the page relies on.
    """
    ckpt: Dict[str, Any] = {
        'clean': sorted(clean),
        'suspect': sorted(suspect),
        'bad': sorted(bad),
    }
    ckpt.update(extra)
    (ctx.target_dir / CKPT_NAME).write_text(json.dumps(ckpt))


def publish_html(ctx) -> None:
    """Copy the page template into the target dir."""
    if HTML_SRC.exists():
        (ctx.target_dir / HTML_NAME).write_bytes(HTML_SRC.read_bytes())


def publish_web(ctx, suspect: Iterable[str] = (),
                clean: Iterable[str] = (), bad: Iterable[str] = ()) -> None:
    """Write a run's START artifacts: graph, fresh event stream, page.

    The checkpoint is deliberately NOT written here.  It is the flow's
    cumulative progress snapshot (``write_ckpt``), owned by the flow's own
    checkpoint step: the bisect purges a stale one on a fresh start so the
    run cannot inherit the previous run's settled sets, and writing one here
    would put it back.  A caller with no checkpoint step of its own should
    call ``write_ckpt`` itself when its state is meaningful.

    Split from the per-stem emission on purpose — this truncates the event
    stream, so calling it mid-run would discard the history the page reads.
    """
    write_graph(ctx)
    init_events(ctx, suspect=suspect, clean=clean, bad=bad)
    publish_html(ctx)
