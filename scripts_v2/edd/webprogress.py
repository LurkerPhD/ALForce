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

THREE JSON FILES, AND NOTHING ELSE.  The page itself is not written here: it
is a static template, and copying a template into a build directory made
every run carry a second copy of a file that never changes.  Rendering and
serving it is done by a process OUTSIDE this repo, which reads these files
straight out of ``build_<corpus>/`` — so the names below are the interface,
they must be plain and relative, and they must stay where they are.
"""

from __future__ import annotations

from contextlib import suppress
import json
from pathlib import Path
import sqlite3
from typing import Any, Dict, Iterable, Optional

from alcorpora.verify import log
from . import events as events_mod
from . import state as st
from . import store

# Artifact names.  Deliberately neutral: both flows write the same files into
# the same target directory, and the page fetches them by these names.
EVENTS_NAME = 'progress_events.jsonl'
GRAPH_NAME = 'progress_graph.json'
CKPT_NAME = 'progress_ckpt.json'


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
    sink = events_mod.get_active_sink()
    if sink is not None and event.get('type') == 'batch':
        with suppress(sqlite3.Error, OSError):
            corpus = ''
            state_path = getattr(ctx, 'state_path', None)
            if state_path is not None:
                corpus = store.corpus_name_for_state_path(Path(state_path))
            payload = dict(event)
            if corpus:
                payload.setdefault('corpus', corpus)
            sink.emit('webprogress.batch', payload, span='webprogress', ts=event['ts'])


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
    if getattr(ctx.deps, 'producer_consumers', None):
        edges = [
            [consumer, producer]
            for producer, consumers in sorted(ctx.deps.producer_consumers.items())
            for consumer in sorted(consumers)
            if producer != consumer
        ]
    else:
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


def publish_web(ctx, suspect: Iterable[str] = (),
                clean: Iterable[str] = (), bad: Iterable[str] = ()) -> None:
    """Write a run's START artifacts: the graph and a fresh event stream.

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


# ── Store-derived progress views (P2b) ────────────────────────
_FAIL_STATUSES = frozenset(getattr(s, 'value', str(s)) for s in st.ALL_FAILS)


def partition_stems(
    stem_status: Dict[str, str],
) -> tuple[list[str], list[str], list[str]]:
    """Partition ``{stem: status}`` into sorted ``(clean, bad, suspect)`` lists."""
    clean: list[str] = []
    bad: list[str] = []
    suspect: list[str] = []
    for key, raw_status in stem_status.items():
        val = getattr(raw_status, 'value', str(raw_status))
        if val == st.STATE_PASS.value:
            clean.append(key)
        elif val in _FAIL_STATUSES:
            bad.append(key)
        else:
            suspect.append(key)
    return sorted(clean), sorted(bad), sorted(suspect)


def derive_ckpt_from_store(
    store_obj: store.Store,
    corpus: str,
    *,
    include_runtime: bool = True,
) -> Dict[str, Any]:
    """Derive a ``progress_ckpt.json`` payload from ``Store`` (stems + units/events).

    Preserves the exact ``clean`` / ``suspect`` / ``bad`` contract consumed by
    the external progress page while optionally attaching live unit/event
    metadata as non-breaking extra fields.
    """
    stem_status = store_obj.stems.get_all(corpus)
    clean, bad, suspect = partition_stems(stem_status)
    ckpt: Dict[str, Any] = {
        'clean': clean,
        'suspect': suspect,
        'bad': bad,
    }
    if not include_runtime:
        return ckpt

    active_rows = store_obj.conn.execute(
        'SELECT unit_key, workflow_id, kind, attempt, started '
        'FROM units WHERE status = "running" ORDER BY started ASC, unit_key ASC',
    ).fetchall()
    ckpt['active_units'] = [dict(r) for r in active_rows]

    hb_rows = store_obj.conn.execute(
        'SELECT ts, unit_key, data_json FROM events '
        'WHERE kind = "unit.heartbeat" ORDER BY id DESC LIMIT 1',
    ).fetchall()
    if hb_rows:
        hb_data = json.loads(hb_rows[0]['data_json']) if hb_rows[0]['data_json'] else {}
        ckpt['latest_heartbeat'] = {
            'ts': hb_rows[0]['ts'],
            'unit_key': hb_rows[0]['unit_key'],
            **hb_data,
        }
    else:
        ckpt['latest_heartbeat'] = None

    bp_rows = store_obj.conn.execute(
        'SELECT ts, unit_key, data_json FROM events '
        'WHERE kind = "build.progress" ORDER BY id DESC LIMIT 1',
    ).fetchall()
    if bp_rows:
        bp_data = json.loads(bp_rows[0]['data_json']) if bp_rows[0]['data_json'] else {}
        ckpt['latest_build'] = {
            'ts': bp_rows[0]['ts'],
            'unit_key': bp_rows[0]['unit_key'],
            **bp_data,
        }
    else:
        ckpt['latest_build'] = None

    tc_rows = store_obj.conn.execute(
        'SELECT ts, unit_key, data_json FROM events '
        'WHERE kind = "agent.tool_call" ORDER BY id DESC LIMIT 5',
    ).fetchall()
    recent_tools: list[Dict[str, Any]] = []
    for row in reversed(tc_rows):
        tdata = json.loads(row['data_json']) if row['data_json'] else {}
        recent_tools.append({
            'ts': row['ts'],
            'unit_key': row['unit_key'],
            'tool_name': str(tdata.get('tool_name', '')),
        })
    ckpt['recent_tools'] = recent_tools
    return ckpt


def derive_events_from_store(
    store_obj: store.Store,
    corpus: str,
    *,
    mode: str = 'target',
    since_id: int = 0,
) -> list[Dict[str, Any]]:
    """Derive ``progress_events.jsonl`` records from ``Store`` stems + events."""
    stem_status = store_obj.stems.get_all(corpus)
    clean, bad, suspect = partition_stems(stem_status)
    c_row = store_obj.corpus.get(corpus)
    init_ts = (c_row['updated'] if c_row and c_row['updated'] else log.now_str())

    out: list[Dict[str, Any]] = [{
        'type': 'init',
        'total': len(stem_status),
        'mode': mode,
        'suspect': suspect,
        'clean': clean,
        'bad': bad,
        'ts': init_ts,
    }]

    rows = store_obj.conn.execute(
        'SELECT id, ts, kind, data_json FROM events '
        'WHERE id > ? AND kind IN ("webprogress.batch", "stem.landed") '
        'ORDER BY id ASC',
        (int(since_id),),
    ).fetchall()
    seq = 0
    for row in rows:
        data = json.loads(row['data_json']) if row['data_json'] else {}
        row_corpus = data.get('corpus')
        if row_corpus and row_corpus != corpus:
            continue
        raw_stems = data.get('stems')
        if raw_stems is None and data.get('stem'):
            raw_stems = [data['stem']]
        if not raw_stems:
            continue
        seq += 1
        outcome = str(data.get('outcome') or '')
        if not outcome:
            st_val = str(data.get('status') or '')
            outcome = (
                'clean' if st_val == st.STATE_PASS.value
                else 'bad' if st_val in _FAIL_STATUSES
                else 'pending'
            )
        out.append({
            'type': 'batch',
            'seq': seq,
            'layer': data.get('layer'),
            'level': int(data.get('level', 0)),
            'parent': data.get('parent'),
            'stems': sorted(str(s) for s in raw_stems),
            'outcome': outcome,
            'ts': row['ts'],
        })
    return out


def export_from_store(
    store_obj: store.Store,
    corpus: str,
    target_dir: Path | str,
    *,
    mode: str = 'target',
    include_runtime: bool = True,
) -> Dict[str, Path]:
    """Atomically export ``progress_ckpt.json`` and ``progress_events.jsonl`` from ``Store``."""
    tdir = Path(target_dir)
    ckpt = derive_ckpt_from_store(store_obj, corpus, include_runtime=include_runtime)
    ev_list = derive_events_from_store(store_obj, corpus, mode=mode)

    ckpt_path = tdir / CKPT_NAME
    events_path = tdir / EVENTS_NAME
    store.atomic_write_text(ckpt_path, json.dumps(ckpt))
    store.atomic_write_text(
        events_path,
        ''.join(json.dumps(ev) + '\n' for ev in ev_list),
    )
    return {'ckpt': ckpt_path, 'events': events_path}


def _count_corpus_lines(
    tree: Path,
    corpus_root: str | None,
    keys: list[str],
    cache: Dict[str, Any],
) -> int | None:
    """Resolve every stem in *keys* under *corpus_root* and sum source line counts."""
    import os
    if not corpus_root or not os.path.isdir(corpus_root) or not keys:
        return None
    graph_path = tree / GRAPH_NAME
    try:
        st_info = graph_path.stat()
    except OSError:
        return None
    sig = f'{st_info.st_mtime_ns}:{st_info.st_size}:{len(keys)}'
    tree_key = str(tree)
    hit = cache.get(tree_key)
    if isinstance(hit, dict) and hit.get('sig') == sig:
        return hit.get('lines')

    idx: dict[str, list[str]] = {}
    for dirpath, dirnames, filenames in os.walk(corpus_root):
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        for fname in filenames:
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, corpus_root).replace(os.sep, '/')
            parts = rel.split('/')
            for i in range(len(parts)):
                idx.setdefault('/'.join(parts[i:]), []).append(full)

    total = 0
    resolved = 0
    for key in keys:
        cand = idx.get(key)
        if not cand:
            continue
        cand.sort(key=lambda p: (p.count('/'), len(p)))
        try:
            with open(cand[0], 'r', errors='replace') as fh:
                total += sum(1 for _ in fh)
            resolved += 1
        except OSError:
            pass

    if resolved == len(keys):
        cache[tree_key] = {'sig': sig, 'lines': total}
        return total
    return None


def _stem_keys_from_graph(graph_path: Path) -> list[str]:
    """Extract stem keys from ``progress_graph.json`` ``layers``."""
    try:
        data = json.loads(graph_path.read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return []
    keys: list[str] = []
    for layer in data.get('layers') or ():
        if isinstance(layer, list):
            keys.extend(str(k) for k in layer)
    return keys


def discover_supervise_corpora(
    repo_root: Path,
    db_path: Path | str | None = None,
    *,
    cache_path: Path | None = Path('/tmp/supervise-lines-cache.json'),
) -> list[Dict[str, Any]]:
    """Discover all corpora with ``progress_graph.json``, refresh DB-backed progress, and count lines."""
    import os
    repo_root = Path(repo_root).resolve()
    by_tree: dict[str, tuple[str, Path, str | None]] = {}

    def _add(name: str, tree_raw: str | Path | None, corpus_root: str | None = None) -> None:
        if not name or not tree_raw:
            return
        tpath = Path(tree_raw)
        if not tpath.is_absolute():
            tpath = repo_root / tpath
        if not (tpath / GRAPH_NAME).is_file():
            return
        real = os.path.realpath(tpath)
        by_tree.setdefault(real, (name, Path(real), corpus_root))

    configs_dir = repo_root / 'configs'
    if configs_dir.is_dir():
        for cfg_path in sorted(configs_dir.glob('f2c_*.json')):
            try:
                cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
            except (OSError, json.JSONDecodeError):
                continue
            name = cfg_path.name[len('f2c_'):-len('.json')]
            _add(name, cfg.get('tree_root') or cfg.get('target_dir'), cfg.get('corpus_root'))

    for bdir in sorted(repo_root.glob('build_*')):
        if bdir.is_dir():
            _add(bdir.name[len('build_'):], bdir)

    cache: Dict[str, Any] = {}
    if cache_path is not None and cache_path.is_file():
        with suppress(OSError, json.JSONDecodeError):
            loaded = json.loads(cache_path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                cache = loaded

    with store.Store(db_path) as s:
        corpus_rows = s.corpus.list_all()
        for crow in corpus_rows:
            if crow.get('target_dir'):
                _add(str(crow['name']), str(crow['target_dir']))

        by_target = {
            os.path.realpath(c['target_dir']): str(c['name'])
            for c in corpus_rows
            if c.get('target_dir')
        }

        out: list[Dict[str, Any]] = []
        for real_tree, (name, tpath, corpus_root) in by_tree.items():
            db_corpus = by_target.get(real_tree)
            if db_corpus is None:
                for cand in (name, f'build_{name}', tpath.name):
                    if s.corpus.get(cand) is not None:
                        db_corpus = cand
                        break
            keys: list[str] = []
            if db_corpus is not None:
                stems = s.stems.get_all(db_corpus)
                if stems:
                    export_from_store(s, db_corpus, tpath)
                    keys = list(stems.keys())
            if not keys:
                keys = _stem_keys_from_graph(tpath / GRAPH_NAME)
            lines = _count_corpus_lines(tpath, corpus_root, keys, cache)
            out.append({
                'name': name,
                'target_dir': str(tpath),
                'lines': lines,
            })

    if cache_path is not None:
        with suppress(OSError):
            cache_path.write_text(json.dumps(cache), encoding='utf-8')
    return out
