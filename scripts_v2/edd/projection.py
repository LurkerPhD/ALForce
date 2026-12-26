"""Read-only SQLite data projection for ``state.db``.

Pure data layer (stdlib + :mod:`edd.store` only — zero Rich/UI imports, zero
presentation strings or colors).  Produces structured snapshots and workflow
trees consumed by ``watch.py``, CLI status, and web exporters.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from . import pricing, store

_TS_FMT = '%Y-%m-%d %H:%M:%S'
STAGE_ORDER = ('setup', 'convert', 'build', 'runtime')
_BUILT_RAW_STATUSES = frozenset({'DIFF', 'TIMEOUT', 'SLOW', 'CRASHED'})
_NOT_BUILT_RAW_STATUSES = frozenset({'F2C_FAIL', 'CONVERT_FAIL', 'BUILD_FAIL'})
_ABI_SHARD_RE = re.compile(r'^_abi_i\d+_r\d+/')
_PROGRESS_GRAPH_CACHE: dict[str, tuple[int, int, list[list[str]], str]] = {}


def _load_progress_graph_cached(target_dir: str) -> tuple[list[list[str]], str]:
    """Read ``progress_graph.json`` with mtime+size cache to avoid per-tick re-parsing."""
    gpath = os.path.join(target_dir, 'progress_graph.json')
    try:
        st = os.stat(gpath)
    except OSError:
        return [], ''
    cached = _PROGRESS_GRAPH_CACHE.get(gpath)
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2], cached[3]
    try:
        gdata = json.loads(Path(gpath).read_text(encoding='utf-8'))
    except (OSError, json.JSONDecodeError):
        return [], ''
    if isinstance(gdata, dict) and isinstance(gdata.get('layers'), list):
        candidate = [
            [str(s) for s in grp if s]
            for grp in gdata['layers']
            if isinstance(grp, list)
        ]
        if candidate:
            mode = str(gdata.get('mode') or 'target')
            _PROGRESS_GRAPH_CACHE[gpath] = (st.st_mtime_ns, st.st_size, candidate, mode)
            return candidate, mode
    return [], ''


def _compiled_cpp_stems(target_dir: str) -> set[str]:
    """Return normalized stem keys whose output object(s) exist and are fresh vs ``.cpp``."""
    td = Path(target_dir)
    obj_dir = td / 'curr' / 'obj'
    cand_dir = td / 'curr' / 'cpp_candidates'
    if not cand_dir.is_dir():
        cand_dir = td / 'cpp_candidates'
    if not obj_dir.is_dir() or not cand_dir.is_dir():
        return set()

    cand_root = str(cand_dir)
    obj_root = str(obj_dir)
    prefix_len = len(cand_root) + (0 if cand_root.endswith(os.sep) else 1)
    by_stem: dict[str, list[tuple[str, str]]] = {}
    try:
        for dirpath, dirnames, filenames in os.walk(cand_root):
            dirnames[:] = [d for d in dirnames if d != '.f2c_work']
            rel_dir = dirpath[prefix_len:] if len(dirpath) > prefix_len else ''
            rel_dir_posix = rel_dir.replace(os.sep, '/') if rel_dir else ''
            for fname in filenames:
                if not fname.endswith('.cpp') or fname == 'common_blocks.cpp':
                    continue
                rel_posix = f'{rel_dir_posix}/{fname}' if rel_dir_posix else fname
                norm = _ABI_SHARD_RE.sub('', rel_posix)
                stem_key = norm[:-4].lower()
                by_stem.setdefault(stem_key, []).append(
                    (rel_posix, os.path.join(dirpath, fname))
                )
    except OSError:
        return set()

    compiled: set[str] = set()
    for stem_key, items in by_stem.items():
        all_fresh = True
        for rel_posix, cpp_full in items:
            try:
                cpp_mtime = os.stat(cpp_full).st_mtime
            except OSError:
                all_fresh = False
                break
            rel_os = rel_posix.replace('/', os.sep) if os.sep != '/' else rel_posix
            base_no_ext = rel_os[:-4]
            found_fresh = False
            for obj_full in (
                os.path.join(obj_root, base_no_ext + '.cpp.o'),
                os.path.join(obj_root, base_no_ext + '.o'),
            ):
                try:
                    st = os.stat(obj_full)
                    if st.st_mtime >= cpp_mtime:
                        found_fresh = True
                        break
                except OSError:
                    continue
            if not found_fresh:
                all_fresh = False
                break
        if all_fresh:
            compiled.add(stem_key)
    return compiled


def _count_compiled_cpp_stems(target_dir: str) -> int:
    """Count candidate stems whose output object(s) exist and are fresh vs ``.cpp``."""
    return len(_compiled_cpp_stems(target_dir))


def _open_readonly(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    uri = f'file:{db_path.resolve()}?mode=ro'
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA busy_timeout = 5000')
    conn.execute('PRAGMA query_only = ON')
    return conn


def _parse_json(raw: str | None) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {'value': parsed}
    except json.JSONDecodeError:
        return {}


def _elapsed_since(ts_str: str, now_dt: datetime) -> float | None:
    if not ts_str:
        return None
    try:
        started = datetime.strptime(ts_str, _TS_FMT)
    except ValueError:
        return None
    return max(0.0, (now_dt - started).total_seconds())


def _duration_between(started: str | None, finished: str | None, now_dt: Any = None) -> float | None:
    """Return elapsed seconds between started and finished (or from started to now_dt)."""
    if not started:
        return None
    if not finished:
        return _elapsed_since(started, now_dt) if now_dt is not None else None
    try:
        s_dt = datetime.fromisoformat(str(started).replace('Z', '+00:00'))
        f_dt = datetime.fromisoformat(str(finished).replace('Z', '+00:00'))
        if (s_dt.tzinfo is None) == (f_dt.tzinfo is None):
            return max(0.0, (f_dt - s_dt).total_seconds())
    except (TypeError, ValueError):
        pass
    if now_dt is not None:
        s_el = _elapsed_since(started, now_dt)
        f_el = _elapsed_since(finished, now_dt)
        if s_el is not None and f_el is not None:
            return max(0.0, s_el - f_el)
        return s_el
    return None


def _tool_detail(data: dict[str, Any]) -> dict[str, Any]:
    """Extract structured tool call details for the hover inspector."""
    detail: dict[str, Any] = {}
    tool_input = data.get('tool_input')
    if isinstance(tool_input, dict):
        shown: dict[str, str] = {}
        for key, val in list(tool_input.items())[:8]:
            text = str(val)
            shown[str(key)] = text[:300] + ('...' if len(text) > 300 else '')
        detail['input'] = shown
    elif tool_input is not None:
        text = str(tool_input)
        detail['input'] = text[:400] + ('...' if len(text) > 400 else '')
    for extra in ('duration_ms', 'status', 'is_error', 'error', 'exit_code'):
        val = data.get(extra)
        if val is not None and val != '':
            if isinstance(val, str):
                detail[extra] = val[:300] + ('...' if len(val) > 300 else '')
            else:
                detail[extra] = val
    return detail


def _parse_usage_record(row: Any) -> dict[str, Any] | None:
    """Parse one ``agent.usage`` row into normalized token/cost metrics."""
    report = dict(row)
    data = _parse_json(report.pop('data_json', '{}'))
    usage = data.get('usage')
    if not isinstance(usage, dict):
        return None

    def number(key: str) -> int | float | None:
        value = usage.get(key)
        if type(value) in (int, float) and value >= 0 and math.isfinite(value):
            return value
        return None

    report['backend'] = data.get('backend') or None
    for k in ('profile', 'client', 'model', 'effort'):
        val = str(data.get(k) or '').strip()
        if val:
            report[k] = val
    for key in ('input_tokens', 'output_tokens', 'cache_read_input_tokens',
                'cache_creation_input_tokens', 'total_cost_usd'):
        report[key] = number(key)

    # Support OpenAI/Codex/Agy/DeepSeek usage field names when Anthropic keys are absent.
    if report['input_tokens'] is None:
        report['input_tokens'] = number('prompt_cache_miss_tokens')
    if report['cache_read_input_tokens'] is None:
        for alias in ('cached_input_tokens', 'cache_read_tokens', 'prompt_cache_hit_tokens'):
            val = number(alias)
            if val is not None:
                report['cache_read_input_tokens'] = val
                break
    if report['cache_creation_input_tokens'] is None:
        report['cache_creation_input_tokens'] = number('cache_write_input_tokens')
    if report['output_tokens'] is None:
        report['output_tokens'] = number('completion_tokens')

    reported_cost = report['total_cost_usd']
    report['reported_cost_usd'] = reported_cost
    est = pricing.calculate_token_cost(
        input_tokens=report['input_tokens'],
        output_tokens=report['output_tokens'],
        cache_read_input_tokens=report['cache_read_input_tokens'],
        cache_creation_input_tokens=report['cache_creation_input_tokens'],
        ts=report.get('ts'),
        model=data.get('pricing_model') or data.get('model'),
    )
    if est.cost_cny is not None or est.cost_usd is not None:
        report['total_cost_cny'] = est.cost_cny
        report['total_cost_usd'] = est.cost_usd
        report['pricing_model'] = est.model_id
        report['pricing_label'] = est.display_name
        report['pricing_tier'] = est.tier
    else:
        report['total_cost_cny'] = None
        report['pricing_model'] = None
        report['pricing_label'] = None
        report['pricing_tier'] = None

    ms = number('duration_ms')
    report['duration_s'] = ms / 1000 if ms is not None else number('duration_seconds')
    return report


def _collect_units_from_entries(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recursively collect unit dicts from workflow tree entries."""
    collected: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        unit = entry.get('unit')
        if isinstance(unit, dict):
            collected.append(unit)
        elif 'unit_key' in entry:
            collected.append(entry)
        children = entry.get('children')
        if isinstance(children, list):
            collected.extend(_collect_units_from_entries(children))
        nested_entries = entry.get('entries')
        if isinstance(nested_entries, list):
            collected.extend(_collect_units_from_entries(nested_entries))
        wf_obj = entry.get('workflow')
        if isinstance(wf_obj, dict) and isinstance(wf_obj.get('entries'), list):
            collected.extend(_collect_units_from_entries(wf_obj['entries']))
        workflows = entry.get('workflows')
        if isinstance(workflows, list):
            for wf in workflows:
                if isinstance(wf, dict) and isinstance(wf.get('entries'), list):
                    collected.extend(_collect_units_from_entries(wf['entries']))
    return collected


def _summarize_units(units: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregated duration, status counts, tool calls, and usage stats."""
    status_counts: dict[str, int] = {}
    started_vals: list[str] = []
    finished_vals: list[str] = []
    running_units: list[dict[str, Any]] = []
    unit_durations: list[float] = []
    total_tool_calls = 0
    total_cost_usd = 0.0
    total_cost_cny = 0.0
    has_cost = False
    has_cost_cny = False
    seen_models: set[str] = set()
    seen_labels: set[str] = set()
    input_tokens = 0
    output_tokens = 0
    cache_read_tokens = 0
    has_tokens = False

    for unit in units:
        if not isinstance(unit, dict):
            continue
        st_name = str(unit.get('status') or '')
        if st_name:
            status_counts[st_name] = status_counts.get(st_name, 0) + 1
        started = str(unit.get('started') or '')
        finished = str(unit.get('finished') or '')
        if started:
            started_vals.append(started)
        if finished:
            finished_vals.append(finished)
        if st_name == 'running':
            running_units.append(unit)
        dur = unit.get('duration_s')
        if dur is not None:
            unit_durations.append(float(dur))
        tc = unit.get('tool_calls_count')
        if isinstance(tc, int):
            total_tool_calls += tc
        usage = unit.get('agent_usage')
        if isinstance(usage, dict):
            cost = usage.get('total_cost_usd')
            if isinstance(cost, (int, float)):
                total_cost_usd += float(cost)
                has_cost = True
            cost_cny = usage.get('total_cost_cny')
            if isinstance(cost_cny, (int, float)):
                total_cost_cny += float(cost_cny)
                has_cost_cny = True
            pm = usage.get('pricing_model')
            pl = usage.get('pricing_label')
            if isinstance(pm, str) and pm:
                seen_models.add(pm)
            if isinstance(pl, str) and pl:
                seen_labels.add(pl)
            in_tok = usage.get('input_tokens')
            out_tok = usage.get('output_tokens')
            cache_tok = usage.get('cache_read_input_tokens')
            if isinstance(in_tok, (int, float)):
                input_tokens += int(in_tok)
                has_tokens = True
            if isinstance(out_tok, (int, float)):
                output_tokens += int(out_tok)
                has_tokens = True
            if isinstance(cache_tok, (int, float)):
                cache_read_tokens += int(cache_tok)
                has_tokens = True

    earliest_started = min(started_vals) if started_vals else ''
    latest_finished = max(finished_vals) if (finished_vals and not running_units) else ''
    unit_duration_s = round(sum(unit_durations), 3) if unit_durations else None

    wall_duration_s: float | None = None
    if earliest_started:
        if running_units:
            best_span: float | None = None
            for ru in running_units:
                ru_dur = ru.get('duration_s')
                if ru_dur is None:
                    ru_dur = ru.get('elapsed_s')
                if ru_dur is None:
                    continue
                ru_start = str(ru.get('started') or '')
                gap = _duration_between(earliest_started, ru_start) if ru_start else 0.0
                if gap is None:
                    gap = 0.0
                span = gap + float(ru_dur)
                if best_span is None or span > best_span:
                    best_span = span
            wall_duration_s = best_span
        elif latest_finished:
            wall_duration_s = _duration_between(earliest_started, latest_finished)

    duration_s = round(wall_duration_s, 3) if wall_duration_s is not None else unit_duration_s
    return {
        'unit_count': len(units),
        'status_counts': status_counts,
        'started': earliest_started,
        'finished': latest_finished,
        'duration_s': duration_s,
        'unit_duration_s': unit_duration_s,
        'tool_calls_count': total_tool_calls,
        'total_cost_usd': round(total_cost_usd, 6) if has_cost else None,
        'total_cost_cny': round(total_cost_cny, 6) if has_cost_cny else None,
        'pricing_model': (
            next(iter(seen_models)) if len(seen_models) == 1
            else ('mixed' if len(seen_models) > 1 else None)
        ),
        'pricing_label': (
            next(iter(seen_labels)) if len(seen_labels) == 1
            else ('Mixed' if len(seen_labels) > 1 else None)
        ),
        'input_tokens': input_tokens if has_tokens else None,
        'output_tokens': output_tokens if has_tokens else None,
        'cache_read_input_tokens': cache_read_tokens if has_tokens else None,
    }


def _tool_summary(data: dict[str, Any]) -> str:
    tool_input = data.get('tool_input')
    if tool_input is None:
        return ''
    if isinstance(tool_input, dict):
        for key in ('command', 'file_path', 'path', 'pattern', 'query'):
            val = tool_input.get(key)
            if isinstance(val, str) and val:
                return val[:80] + ('...' if len(val) > 80 else '')
        text = json.dumps(tool_input, ensure_ascii=False)
        return text[:80] + ('...' if len(text) > 80 else '')
    text = str(tool_input)
    return text[:80] + ('...' if len(text) > 80 else '')


def _safe_rows(
    conn: sqlite3.Connection,
    sql: str,
    params: tuple[Any, ...] = (),
) -> list[sqlite3.Row]:
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def _parse_json_list(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def _corpus_dependency_layers(
    conn: sqlite3.Connection,
    corpus: str,
    target_dir: str,
    *,
    compiled_stems: set[str] | None = None,
    gate_flags: tuple[bool, bool] | None = None,
) -> dict[str, Any]:
    """Build consumer-to-producer dependency layer view for one corpus."""
    stem_rows = _safe_rows(
        conn,
        'SELECT stem, status FROM stems '
        'WHERE corpus = ? AND status != "" AND stem != ? '
        'ORDER BY sort_order ASC, stem ASC',
        (corpus, store.BASELINE_KEY),
    )
    stem_raw: dict[str, str] = {
        str(r['stem']): str(r['status'] or '')
        for r in stem_rows
        if r['stem']
    }

    bs_rows = _safe_rows(
        conn,
        'SELECT clean_json, suspect_json, bad_json, layer_queue_json, cur_converted_json '
        'FROM bisect_state WHERE corpus = ?',
        (corpus,),
    )
    clean_set: set[str] = set()
    bad_set: set[str] = set()
    suspect_set: set[str] = set()
    cur_converted_set: set[str] = set()
    layer_queue: list[Any] = []
    if bs_rows:
        bs = bs_rows[0]
        clean_set = {str(s) for s in _parse_json_list(bs['clean_json']) if s}
        bad_set = {str(s) for s in _parse_json_list(bs['bad_json']) if s}
        suspect_set = {str(s) for s in _parse_json_list(bs['suspect_json']) if s}
        cur_converted_set = {str(s) for s in _parse_json_list(bs['cur_converted_json']) if s}
        layer_queue = _parse_json_list(bs['layer_queue_json'])

    raw_layers: list[list[str]] = []
    mode = ''
    if target_dir:
        raw_layers, mode = _load_progress_graph_cached(target_dir)

    if not raw_layers and layer_queue:
        by_idx: dict[int, list[str]] = {}
        seen_in_q: set[str] = set()
        for entry in layer_queue:
            if not (isinstance(entry, (list, tuple)) and len(entry) >= 2):
                continue
            try:
                lidx = int(entry[0])
            except (TypeError, ValueError):
                continue
            stems_in_layer = [str(s) for s in entry[1] if s] if isinstance(entry[1], list) else []
            if stems_in_layer:
                by_idx[lidx] = stems_in_layer
                seen_in_q.update(stems_in_layer)
        known_ordered = list(stem_raw.keys()) + sorted(
            (clean_set | bad_set | suspect_set) - set(stem_raw)
        )
        missing = [s for s in known_ordered if s not in seen_in_q]
        if missing:
            by_idx[0] = missing + by_idx.get(0, [])
        if by_idx:
            raw_layers = [by_idx[k] for k in sorted(by_idx)]
            mode = 'bisect'

    if not raw_layers:
        ordered = list(stem_raw.keys()) + sorted(
            (clean_set | bad_set | suspect_set) - set(stem_raw)
        )
        if ordered:
            raw_layers = [ordered]
            mode = 'flat'

    scanned, all_built = (
        gate_flags if gate_flags is not None else _corpus_gate_flags(conn, corpus, len(stem_raw))
    )
    has_todo_wip = any(st in ('TODO', 'WIP') for st in stem_raw.values())
    eff_compiled = (
        compiled_stems
        if compiled_stems is not None
        else (
            _compiled_cpp_stems(target_dir)
            if (scanned and not all_built and has_todo_wip and target_dir)
            else set()
        )
    )

    layers_out: list[dict[str, Any]] = []
    tot_unprocessed = 0
    tot_converted = 0
    tot_built = 0
    tot_tested = 0
    tot_stems = 0

    for idx, grp in enumerate(raw_layers):
        l_unprocessed = 0
        l_converted = 0
        l_built = 0
        l_tested = 0
        items: list[dict[str, Any]] = []
        for s in grp:
            raw_st = stem_raw.get(s, '')
            if raw_st == 'PASS' or s in clean_set:
                st_cat = 'tested'
                l_tested += 1
            else:
                is_compiled = False
                if scanned and eff_compiled and raw_st in ('TODO', 'WIP'):
                    s_key = os.path.splitext(s)[0].replace('\\', '/').lower()
                    is_compiled = (
                        s_key in eff_compiled or s_key.removeprefix('build/') in eff_compiled
                    )
                if (
                    raw_st in _BUILT_RAW_STATUSES
                    or (raw_st in ('TODO', 'WIP') and (all_built or is_compiled))
                    or (s in cur_converted_set and all_built and raw_st not in _NOT_BUILT_RAW_STATUSES)
                ):
                    st_cat = 'built'
                    l_built += 1
                elif raw_st == 'BUILD_FAIL' or (raw_st in ('TODO', 'WIP') and scanned and not all_built):
                    st_cat = 'converted'
                    l_converted += 1
                else:
                    st_cat = 'unprocessed'
                    l_unprocessed += 1
            items.append({
                'stem': s,
                'state': st_cat,
                'raw_status': raw_st,
                'in_cpp': s in cur_converted_set,
            })
        tot_unprocessed += l_unprocessed
        tot_converted += l_converted
        tot_built += l_built
        tot_tested += l_tested
        tot_stems += len(items)
        layers_out.append({
            'index': idx,
            'total': len(items),
            'unprocessed': l_unprocessed,
            'converted': l_converted,
            'built': l_built,
            'tested': l_tested,
            'stems': items,
        })

    return {
        'mode': mode,
        'total': tot_stems,
        'unprocessed': tot_unprocessed,
        'converted': tot_converted,
        'built': tot_built,
        'tested': tot_tested,
        'layers': layers_out,
    }


def _corpus_gate_flags(
    conn: sqlite3.Connection,
    corpus: str,
    total: int,
) -> tuple[bool, bool]:
    """Return ``(scanned, all_built)`` flags for a corpus without letting
    resumed-run ``stage_gate(convert)`` invalidate an existing C++ build gate.
    """
    conv_rows = _safe_rows(
        conn,
        """SELECT id, status FROM units WHERE corpus=? AND
           kind='u_convert_candidates' ORDER BY id DESC LIMIT 1""",
        (corpus,),
    )
    conv_row = conv_rows[0] if conv_rows else None
    last_conv_id = int(conv_row['id']) if conv_row else 0
    if conv_row and conv_row['status'] != 'completed':
        return False, False

    rows = _safe_rows(
        conn,
        """SELECT status, result_json FROM units WHERE corpus=? AND
           (kind='u_convert_candidates' OR (kind='stage_gate' AND stage='convert'))
           ORDER BY id DESC LIMIT 1""",
        (corpus,),
    )
    scanned = False
    if rows and rows[0]['status'] == 'completed':
        result = _parse_json(rows[0]['result_json'])
        scanned = result.get('ok') is True or (
            result.get('passed') is True and result.get('n_total') == total
        )

    b_rows = _safe_rows(
        conn,
        """SELECT status, result_json FROM units WHERE corpus=? AND id>? AND
           (kind='u_sweep_build_all_cpp' OR (kind='stage_gate' AND stage='build'))
           ORDER BY id DESC LIMIT 1""",
        (corpus, last_conv_id),
    )
    all_built = False
    if b_rows and b_rows[0]['status'] == 'completed':
        result = _parse_json(b_rows[0]['result_json'])
        all_built = (result.get('passed') is True and result.get('n_total') == total) or (
            result.get('build_ok') is True and result.get('n_stems') == total
        )
    return scanned, all_built


def _corpus_progress(conn: sqlite3.Connection, corpus: str,
                     counts: dict[str, int],
                     target_dir: str = '',
                     *,
                     compiled_stems: set[str] | None = None,
                     gate_flags: tuple[bool, bool] | None = None) -> dict[str, int]:
    """Count stems with evidence for each phase, excluding the baseline."""
    total = sum(counts.values())
    runtime = counts.get('PASS', 0)
    built = runtime + sum(counts.get(k, 0) for k in ('DIFF', 'TIMEOUT', 'SLOW', 'CRASHED'))
    converted = built + counts.get('BUILD_FAIL', 0)
    # TODO and WIP alone say nothing about conversion. After a completed
    # scan they are candidates, and after the all-C++ gate they also built.
    scanned, all_built = (
        gate_flags if gate_flags is not None else _corpus_gate_flags(conn, corpus, total)
    )
    if scanned or all_built:
        converted += counts.get('TODO', 0) + counts.get('WIP', 0)
    if all_built:
        built = converted - counts.get('BUILD_FAIL', 0)
    elif scanned and (compiled_stems is not None or target_dir):
        compiled = (
            len(compiled_stems)
            if compiled_stems is not None
            else _count_compiled_cpp_stems(target_dir)
        )
        built = min(max(0, converted - counts.get('BUILD_FAIL', 0)), max(built, compiled))
    return {'convert': converted, 'build': built, 'runtime': runtime}


def _latest_agent_usage(conn: sqlite3.Connection, corpus: str | None) -> dict[str, Any] | None:
    """Project one usage event without adding overlapping provider summaries."""
    sql = """SELECT e.id, e.ts, e.workflow_id, e.run_id, e.unit_key, e.data_json
             FROM events e WHERE e.kind='agent.usage'"""
    params = ()
    if corpus:
        sql += """ AND EXISTS (SELECT 1 FROM units u WHERE u.workflow_id=e.workflow_id
                  AND u.run_id=e.run_id AND u.unit_key=e.unit_key AND u.corpus=?)"""
        params = (store.canonical_corpus_name(corpus),)
    rows = _safe_rows(conn, sql + ' ORDER BY e.id DESC LIMIT 1', params)
    if not rows:
        return None
    report = _parse_usage_record(rows[0])
    if report is not None and report.get('unit_key') and not report.get('client'):
        wf_id = str(report.get('workflow_id') or '')
        if wf_id:
            meta_rows = _safe_rows(
                conn,
                'SELECT data_json FROM events WHERE kind="agent.meta" AND unit_key=? '
                'AND (workflow_id=? OR workflow_id="") ORDER BY (workflow_id=?) DESC, id DESC LIMIT 1',
                (str(report['unit_key']), wf_id, wf_id),
            )
        else:
            meta_rows = _safe_rows(
                conn,
                'SELECT data_json FROM events WHERE kind="agent.meta" AND unit_key=? '
                'AND workflow_id="" ORDER BY id DESC LIMIT 1',
                (str(report['unit_key']),),
            )
        if meta_rows:
            mdata = _parse_json(meta_rows[0]['data_json'])
            for k in ('profile', 'client', 'model', 'effort'):
                val = str(mdata.get(k) or '').strip()
                if val and not report.get(k):
                    report[k] = val
    return report


def collect_snapshot(
    db_path: Path | str | None = None,
    *,
    corpus: str | None = None,
    recent_tools: int = 10,
    recent_units: int = 10,
    unit_offset: int = 0,
    tool_offset: int = 0,
) -> dict[str, Any]:
    """Collect a read-only observability snapshot from ``state.db``."""
    resolved = (
        Path(db_path).expanduser().resolve()
        if db_path is not None else store.default_db_path()
    )
    now_dt = datetime.now()
    collected_at = now_dt.strftime(_TS_FMT)

    empty: dict[str, Any] = {
        'db_path': str(resolved),
        'db_exists': False,
        'collected_at': collected_at,
        'active_units': [],
        'recent_units': [],
        'units_total': 0,
        'stop_requested': None,
        'latest_heartbeat': None,
        'latest_agent_usage': None,
        'recent_tool_calls': [],
        'tool_calls_total': 0,
        'build_progress': None,
        'test_progress': {'total': 0, 'counts': {}, 'latest': None},
        'bench_progress': {'total': 0, 'counts': {}, 'latest': None},
        'corpora': {},
        'todo': {'total': 0, 'open': 0, 'pending': 0, 'done': 0, 'skip': 0, 'open_items': []},
        'alerts': {'open': 0, 'acked': 0, 'resolved': 0, 'recent': []},
        'issues': {
            'total': 0,
            'active': 0,
            'open': 0,
            'in_progress': 0,
            'reproduced': 0,
            'fixed': 0,
            'wontfix': 0,
            'active_items': [],
        },
    }

    conn = _open_readonly(resolved)
    if conn is None:
        return empty

    try:
        snap = dict(empty)
        snap['db_exists'] = True
        snap['latest_agent_usage'] = _latest_agent_usage(conn, corpus)

        # 1. Active & recent units
        active_rows = _safe_rows(
            conn,
            'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
            'parent_unit_key, corpus, stage, kind, status, outcome, '
            'attempt, result_json, git_commit, agent_pgid, agent_started, '
            'started, finished '
            'FROM units WHERE status = "running" ORDER BY started ASC, id ASC',
        )
        active_units: list[dict[str, Any]] = []
        for r in active_rows:
            d = dict(r)
            elapsed = _elapsed_since(d['started'], now_dt)
            d['elapsed_s'] = elapsed
            d['duration_s'] = elapsed
            d['result'] = _parse_json(d.get('result_json'))
            active_units.append(d)
        snap['active_units'] = active_units

        u_cnt = _safe_rows(conn, 'SELECT COUNT(*) AS n FROM units')
        snap['units_total'] = int(u_cnt[0]['n']) if u_cnt else 0

        recent_id_rows = _safe_rows(
            conn,
            'SELECT id FROM units '
            'ORDER BY COALESCE(NULLIF(finished, ""), started) DESC, id DESC '
            'LIMIT ? OFFSET ?',
            (int(recent_units), max(0, int(unit_offset))),
        )
        recent_unit_rows: list[sqlite3.Row] = []
        if recent_id_rows:
            id_order = [int(r['id']) for r in recent_id_rows]
            by_id: dict[int, sqlite3.Row] = {}
            for chunk_start in range(0, len(id_order), 900):
                chunk = id_order[chunk_start : chunk_start + 900]
                iph = ','.join('?' for _ in chunk)
                for row in _safe_rows(
                    conn,
                    'SELECT id, unit_key, workflow_id, run_id, parent_workflow_id, '
                    'parent_unit_key, corpus, stage, kind, status, outcome, '
                    'attempt, result_json, git_commit, started, finished '
                    f'FROM units WHERE id IN ({iph})',
                    tuple(chunk),
                ):
                    by_id[int(row['id'])] = row
            recent_unit_rows = [by_id[uid] for uid in id_order if uid in by_id]
        recent_units_list: list[dict[str, Any]] = []
        for r in recent_unit_rows:
            d = dict(r)
            d['duration_s'] = _duration_between(d.get('started'), d.get('finished'), now_dt)
            d['result'] = _parse_json(d.get('result_json'))
            recent_units_list.append(d)

        unit_keys = list({
            str(u.get('unit_key') or '')
            for u in (*active_units, *recent_units_list)
            if u.get('unit_key')
        })
        if unit_keys:
            ph = ','.join('?' for _ in unit_keys)
            tc_cnt_rows = _safe_rows(
                conn,
                f'SELECT workflow_id, unit_key, COUNT(*) AS n FROM events '
                f'WHERE kind = "agent.tool_call" AND unit_key IN ({ph}) '
                f'GROUP BY workflow_id, unit_key',
                unit_keys,
            )
            tool_counts_by_wf = {
                (str(r['workflow_id'] or ''), str(r['unit_key'])): int(r['n'])
                for r in tc_cnt_rows
            }

            usage_rows = _safe_rows(
                conn,
                f'SELECT workflow_id, unit_key, ts, data_json FROM events '
                f'WHERE kind = "agent.usage" AND unit_key IN ({ph}) '
                f'ORDER BY id ASC',
                unit_keys,
            )
            usage_by_wf: dict[tuple[str, str], dict[str, Any]] = {}
            for ur in usage_rows:
                parsed = _parse_usage_record(ur)
                if parsed is not None:
                    usage_by_wf[(str(ur['workflow_id'] or ''), str(ur['unit_key']))] = parsed

            hb_rows = _safe_rows(
                conn,
                f'SELECT workflow_id, unit_key, ts, data_json FROM events '
                f'WHERE kind = "unit.heartbeat" AND unit_key IN ({ph}) '
                f'ORDER BY id ASC',
                unit_keys,
            )
            hb_by_wf: dict[tuple[str, str], dict[str, Any]] = {}
            for hr in hb_rows:
                hdata = _parse_json(hr['data_json'])
                hdata['ts'] = hr['ts']
                hb_by_wf[(str(hr['workflow_id'] or ''), str(hr['unit_key']))] = hdata

            meta_rows = _safe_rows(
                conn,
                f'SELECT workflow_id, unit_key, ts, data_json FROM events '
                f'WHERE kind = "agent.meta" AND unit_key IN ({ph}) '
                f'ORDER BY id ASC',
                unit_keys,
            )
            meta_by_wf: dict[tuple[str, str], dict[str, Any]] = {}
            for mr in meta_rows:
                mdata = _parse_json(mr['data_json'])
                if mdata:
                    meta_by_wf[(str(mr['workflow_id'] or ''), str(mr['unit_key']))] = mdata

            def _lookup_wf(mapping: dict[tuple[str, str], Any], u_wf: str, ukey: str) -> Any:
                if (u_wf, ukey) in mapping:
                    return mapping[(u_wf, ukey)]
                if not u_wf:
                    return None
                return mapping.get(('', ukey))

            for u in (*active_units, *recent_units_list):
                ukey = str(u.get('unit_key') or '')
                u_wf = str(u.get('workflow_id') or '')
                tc_n = tool_counts_by_wf.get((u_wf, ukey))
                if tc_n is None and u_wf:
                    tc_n = tool_counts_by_wf.get(('', ukey))
                u['tool_calls_count'] = int(tc_n or 0)
                usage_val = _lookup_wf(usage_by_wf, u_wf, ukey)
                if usage_val is not None:
                    u['agent_usage'] = usage_val
                hb_val = _lookup_wf(hb_by_wf, u_wf, ukey)
                if hb_val is not None:
                    u['heartbeat'] = hb_val
                meta_val = _lookup_wf(meta_by_wf, u_wf, ukey)
                if meta_val is not None:
                    u['agent_meta'] = meta_val

        snap['recent_units'] = recent_units_list

        # 2. Stop-requested banner
        stop_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "stop.requested" ORDER BY id DESC LIMIT 1',
        )
        if stop_rows:
            sr = stop_rows[0]
            stop_id = int(sr['id'])
            sdata = _parse_json(sr['data_json'])
            target_wf = str(sdata.get('target') or sr['workflow_id'] or '')
            settled = _safe_rows(
                conn,
                'SELECT e.data_json FROM events e '
                'LEFT JOIN units u ON u.unit_key = e.unit_key AND u.workflow_id = e.workflow_id '
                'WHERE e.kind IN ("unit.finish", "workflow.exit") AND e.id > ? '
                'AND (? = "" OR e.workflow_id = ? OR u.parent_workflow_id = ?)',
                (stop_id, target_wf, target_wf, target_wf),
            )
            already_stopped = any(
                _parse_json(row['data_json']).get('status') in ('paused', 'aborted')
                for row in settled
            )
            if not already_stopped and target_wf:
                aborted_wf = _safe_rows(
                    conn,
                    'SELECT 1 FROM units '
                    'WHERE (workflow_id = ? OR parent_workflow_id = ?) '
                    'AND status IN ("paused", "aborted") '
                    '  AND COALESCE(NULLIF(finished, ""), started) >= ? '
                    'LIMIT 1',
                    (target_wf, target_wf, sr['ts']),
                )
                already_stopped = bool(aborted_wf)
            if not already_stopped:
                snap['stop_requested'] = {
                    'id': stop_id,
                    'ts': sr['ts'],
                    'run_id': sr['run_id'],
                    'workflow_id': sr['workflow_id'],
                    'unit_key': sr['unit_key'],
                    'reason': str(sdata.get('reason', '')),
                    'target': str(sdata.get('target', '')),
                }

        # 3. Latest heartbeat
        hb_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, span, data_json '
            'FROM events WHERE kind = "unit.heartbeat" ORDER BY id DESC LIMIT 1',
        )
        if hb_rows:
            hr = hb_rows[0]
            hdata = _parse_json(hr['data_json'])
            snap['latest_heartbeat'] = {
                'id': int(hr['id']),
                'ts': hr['ts'],
                'unit_key': hr['unit_key'],
                'elapsed_s': hdata.get('elapsed_s'),
                'last_tool_call': hdata.get('last_tool_call'),
                'output_lines': hdata.get('output_lines', 0),
                'output_bytes': hdata.get('output_bytes', 0),
                'idle_s': hdata.get('idle_s'),
                'in_flight_tool': hdata.get('in_flight_tool'),
                'tool_calls': hdata.get('tool_calls', 0),
                'state': hdata.get('state'),
            }

        # 4. Paginated agent tool calls
        tc_cnt = _safe_rows(
            conn,
            'SELECT COUNT(*) AS n FROM events WHERE kind = "agent.tool_call"',
        )
        snap['tool_calls_total'] = int(tc_cnt[0]['n']) if tc_cnt else 0

        tc_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "agent.tool_call" ORDER BY id DESC LIMIT ? OFFSET ?',
            (int(recent_tools), max(0, int(tool_offset))),
        )
        tool_calls: list[dict[str, Any]] = []
        for tr in reversed(tc_rows):
            tdata = _parse_json(tr['data_json'])
            tc_item: dict[str, Any] = {
                'id': int(tr['id']),
                'ts': tr['ts'],
                'unit_key': tr['unit_key'],
                'backend': str(tdata.get('backend', '')),
                'tool_name': str(tdata.get('tool_name', '')),
                'tool_call_id': str(tdata.get('tool_call_id', '')),
                'summary': _tool_summary(tdata),
                'detail': _tool_detail(tdata),
            }
            for mk in ('profile', 'client', 'model', 'effort'):
                mv = str(tdata.get(mk) or '').strip()
                if mv:
                    tc_item[mk] = mv
            tool_calls.append(tc_item)
        if tool_calls:
            tc_ids = [int(tc['id']) for tc in tool_calls]
            ph = ','.join('?' for _ in tc_ids)
            wf_rows = _safe_rows(
                conn,
                f'SELECT id, workflow_id FROM events WHERE id IN ({ph})',
                tc_ids,
            )
            wf_by_id = {int(r['id']): str(r['workflow_id'] or '') for r in wf_rows}
            for tc in tool_calls:
                tc['workflow_id'] = wf_by_id.get(int(tc['id']), '')
            missing_meta_units = list({
                str(tc.get('unit_key') or '')
                for tc in tool_calls
                if tc.get('unit_key') and not tc.get('client')
            })
            if missing_meta_units:
                uph = ','.join('?' for _ in missing_meta_units)
                tc_meta_rows = _safe_rows(
                    conn,
                    f'SELECT workflow_id, unit_key, data_json FROM events '
                    f'WHERE kind = "agent.meta" AND unit_key IN ({uph}) ORDER BY id ASC',
                    missing_meta_units,
                )
                tc_meta_by_wf = {
                    (str(r['workflow_id'] or ''), str(r['unit_key'])): _parse_json(r['data_json'])
                    for r in tc_meta_rows
                }
                for tc in tool_calls:
                    ukey = str(tc.get('unit_key') or '')
                    tc_wf = str(tc.get('workflow_id') or '')
                    mdata = tc_meta_by_wf.get((tc_wf, ukey))
                    if mdata is None and tc_wf:
                        mdata = tc_meta_by_wf.get(('', ukey))
                    if mdata:
                        for mk in ('profile', 'client', 'model', 'effort'):
                            mv = str(mdata.get(mk) or '').strip()
                            if mv and not tc.get(mk):
                                tc[mk] = mv
        snap['recent_tool_calls'] = tool_calls

        # 5. Latest build progress
        bp_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, workflow_id, unit_key, data_json '
            'FROM events WHERE kind = "build.progress" ORDER BY id DESC LIMIT 1',
        )
        if bp_rows:
            br = bp_rows[0]
            bdata = _parse_json(br['data_json'])
            cur = int(bdata.get('current', 0))
            tot = int(bdata.get('total', 0))
            snap['build_progress'] = {
                'id': int(br['id']),
                'ts': br['ts'],
                'unit_key': br['unit_key'],
                'current': cur,
                'total': tot,
                'pct': round((100.0 * cur / tot), 1) if tot > 0 else 0.0,
                'line': str(bdata.get('line', '')),
                'label': str(bdata.get('label', '')),
            }

        # 6. Test & bench progress
        test_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, unit_key, data_json '
            'FROM events WHERE kind = "test.result" ORDER BY id DESC LIMIT 5000',
        )
        if test_rows:
            latest_tr = test_rows[0]
            latest_run = latest_tr['run_id']
            counts: dict[str, int] = {}
            total_tests = 0
            for tr in test_rows:
                if latest_run and tr['run_id'] != latest_run:
                    continue
                st_val = str(_parse_json(tr['data_json']).get('status', 'UNKNOWN'))
                counts[st_val] = counts.get(st_val, 0) + 1
                total_tests += 1
            ldata = _parse_json(latest_tr['data_json'])
            snap['test_progress'] = {
                'total': total_tests,
                'counts': counts,
                'latest': {
                    'id': int(latest_tr['id']),
                    'ts': latest_tr['ts'],
                    'test': str(ldata.get('test', '')),
                    'config': str(ldata.get('config', '')),
                    'status': str(ldata.get('status', '')),
                    'elapsed_s': ldata.get('elapsed_s', 0.0),
                },
            }

        bench_rows = _safe_rows(
            conn,
            'SELECT id, ts, run_id, unit_key, data_json '
            'FROM events WHERE kind = "bench.case" ORDER BY id DESC LIMIT 5000',
        )
        if bench_rows:
            latest_br = bench_rows[0]
            latest_run = latest_br['run_id']
            bcounts: dict[str, int] = {}
            total_bench = 0
            for br in bench_rows:
                if latest_run and br['run_id'] != latest_run:
                    continue
                st_val = str(_parse_json(br['data_json']).get('status', 'UNKNOWN'))
                bcounts[st_val] = bcounts.get(st_val, 0) + 1
                total_bench += 1
            lbdata = _parse_json(latest_br['data_json'])
            snap['bench_progress'] = {
                'total': total_bench,
                'counts': bcounts,
                'latest': {
                    'id': int(latest_br['id']),
                    'ts': latest_br['ts'],
                    'case_id': str(lbdata.get('case_id', '')),
                    'status': str(lbdata.get('status', '')),
                    'elapsed_s': lbdata.get('elapsed_s', 0.0),
                    'corpus': str(lbdata.get('corpus', '')),
                    'stem': str(lbdata.get('stem', '')),
                },
            }

        # 7. Corpus stem status summaries (canonical corpus keys only)
        if corpus:
            canon_filter = store.canonical_corpus_name(corpus)
            corpus_rows = _safe_rows(
                conn,
                'SELECT name, target_dir, origin_ok, updated '
                'FROM corpus WHERE name = ?',
                (canon_filter,),
            )
        else:
            corpus_rows = _safe_rows(
                conn,
                'SELECT name, target_dir, origin_ok, updated '
                'FROM corpus ORDER BY name',
            )
        corpora: dict[str, Any] = {}
        for cr in corpus_rows:
            cname = cr['name']
            s_rows = _safe_rows(
                conn,
                'SELECT status, COUNT(*) AS n FROM stems '
                'WHERE corpus = ? AND status != "" AND stem != ? '
                'GROUP BY status',
                (cname, store.BASELINE_KEY),
            )
            scounts = {str(r['status']): int(r['n']) for r in s_rows}
            br_rows = _safe_rows(
                conn,
                'SELECT stage, side, ok, passed, total, cpu_seconds, '
                'case_sum_seconds, wall_seconds, origin_cpu_seconds, ratio, '
                'git_commit, ts '
                'FROM bench_runs WHERE corpus = ? AND side != "fortran" '
                'ORDER BY id DESC LIMIT 1',
                (cname,),
            )
            latest_bench = dict(br_rows[0]) if br_rows else None
            target_dir = str(cr['target_dir'] or '')
            total_stems = sum(scounts.values())
            has_todo_wip = (scounts.get('TODO', 0) + scounts.get('WIP', 0)) > 0
            scanned, all_built = _corpus_gate_flags(conn, cname, total_stems)
            compiled_stems = (
                _compiled_cpp_stems(target_dir)
                if (scanned and not all_built and has_todo_wip and target_dir)
                else set()
            )
            corpora[cname] = {
                'total': total_stems,
                'counts': scounts,
                'progress': _corpus_progress(
                    conn, cname, scounts,
                    target_dir=target_dir,
                    compiled_stems=compiled_stems,
                    gate_flags=(scanned, all_built),
                ),
                'target_dir': target_dir,
                'dependency_layers': _corpus_dependency_layers(
                    conn, cname, target_dir,
                    compiled_stems=compiled_stems,
                    gate_flags=(scanned, all_built),
                ),
                'origin_ok': bool(cr['origin_ok']),
                'updated': cr['updated'],
                'latest_bench': latest_bench,
            }
        snap['corpora'] = corpora

        # 8. Todo summary
        todo_counts_rows = _safe_rows(
            conn,
            'SELECT status, COUNT(*) AS n FROM todo GROUP BY status',
        )
        tcounts = {str(r['status']): int(r['n']) for r in todo_counts_rows}
        open_rows = _safe_rows(
            conn,
            'SELECT id, kind, stem, test, fail_type, retries '
            'FROM todo WHERE status = "open" ORDER BY id LIMIT 10',
        )
        snap['todo'] = {
            'total': sum(tcounts.values()),
            'open': tcounts.get('open', 0),
            'pending': tcounts.get('pending', 0),
            'done': tcounts.get('done', 0),
            'skip': tcounts.get('skip', 0),
            'open_items': [dict(r) for r in open_rows],
        }

        # 9. Alerts summary
        alert_count_rows = _safe_rows(
            conn,
            'SELECT status, COUNT(*) AS n FROM alerts GROUP BY status',
        )
        acounts = {str(r['status']): int(r['n']) for r in alert_count_rows}
        recent_alert_rows = _safe_rows(
            conn,
            'SELECT id, dedupe_key, severity, kind, corpus, workflow_id, status, '
            'summary, occurrences, updated_at '
            'FROM alerts WHERE status IN ("open", "acked") '
            'ORDER BY id DESC LIMIT 5',
        )
        snap['alerts'] = {
            'open': acounts.get('open', 0),
            'acked': acounts.get('acked', 0),
            'resolved': acounts.get('resolved', 0),
            'recent': [dict(r) for r in recent_alert_rows],
        }

        # 10. Issues summary (parallel tracker; table may not exist on older DBs)
        issue_count_rows = _safe_rows(
            conn,
            'SELECT status, COUNT(*) AS n FROM issues GROUP BY status',
        )
        icounts = {str(r['status']): int(r['n']) for r in issue_count_rows}
        i_open = icounts.get('open', 0)
        i_in_prog = icounts.get('in_progress', 0)
        i_repro = icounts.get('reproduced', 0)
        active_issue_rows = _safe_rows(
            conn,
            'SELECT id, title, category, severity, status, corpus, metric, '
            'repro_case, updated_at '
            'FROM issues WHERE status IN ("open", "in_progress", "reproduced") '
            'ORDER BY id DESC LIMIT 10',
        )
        snap['issues'] = {
            'total': sum(icounts.values()),
            'active': i_open + i_in_prog + i_repro,
            'open': i_open,
            'in_progress': i_in_prog,
            'reproduced': i_repro,
            'fixed': icounts.get('fixed', 0),
            'wontfix': icounts.get('wontfix', 0),
            'active_items': [dict(r) for r in active_issue_rows],
        }

        return snap
    finally:
        conn.close()


def format_snapshot_json(snapshot: dict[str, Any]) -> str:
    """Serialize *snapshot* as indented JSON."""
    return json.dumps(snapshot, indent=2) + '\n'


def _make_order_key_fn(
    units: list[dict[str, Any]],
) -> Callable[[dict[str, Any]], tuple[int, int]]:
    """Return a comparator key preserving DB insertion order (``id ASC``)."""
    seq_by_obj = {id(u): idx for idx, u in enumerate(units)}

    def _order_key(u: dict[str, Any]) -> tuple[int, int]:
        uid = u.get('id')
        if uid is not None:
            return (0, int(uid))
        return (1, seq_by_obj.get(id(u), 0))

    return _order_key


def _unit_inst_key(u: dict[str, Any]) -> tuple[Any, ...]:
    uid = u.get('id')
    if uid is not None:
        return (uid,)
    return (id(u),)


def _pick_parent_unit(
    candidates: list[dict[str, Any]],
    child_order_key: tuple[int, int],
    order_key_fn: Callable[[dict[str, Any]], tuple[int, int]],
) -> dict[str, Any]:
    ordered = sorted(candidates, key=order_key_fn)
    prior = [u for u in ordered if order_key_fn(u) <= child_order_key]
    if not prior:
        return ordered[0]
    last_key = order_key_fn(prior[-1])
    same_pos = [u for u in prior if order_key_fn(u) == last_key]
    failing = [
        u for u in same_pos
        if u.get('outcome') in ('not_passed', 'failed') or u.get('status') == 'failed'
    ]
    if failing:
        return failing[-1]
    return prior[-1]


def _build_wf_nodes(
    items: list[dict[str, Any]],
    *,
    order_key_fn: Callable[[dict[str, Any]], tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Build nested workflow/unit nodes strictly from DB parent columns and insertion order."""
    key_fn = order_key_fn or _make_order_key_fn(items)
    wf_units: dict[str, list[dict[str, Any]]] = {}
    ukeys_by_wf: dict[str, set[str]] = {}
    parent_by_wid: dict[str, str] = {}
    parent_unit_by_wid: dict[str, str] = {}

    for u in items:
        wid = str(u.get('workflow_id') or '-')
        wf_units.setdefault(wid, []).append(u)
        ukey = str(u.get('unit_key') or '')
        if ukey:
            ukeys_by_wf.setdefault(wid, set()).add(ukey)

    for u in items:
        wid = str(u.get('workflow_id') or '-')
        pwid = str(u.get('parent_workflow_id') or '').strip()
        if pwid and pwid != wid and wid not in parent_by_wid:
            parent_by_wid[wid] = pwid
        puk = str(u.get('parent_unit_key') or '').strip()
        if puk and puk not in ukeys_by_wf.get(wid, ()) and wid not in parent_unit_by_wid:
            parent_unit_by_wid[wid] = puk

    for w_items in wf_units.values():
        w_items.sort(key=key_fn)

    units_by_wf_ukey: dict[tuple[str, str], list[dict[str, Any]]] = {}
    units_by_ukey: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for wid, w_items in wf_units.items():
        for u in w_items:
            ukey = str(u.get('unit_key') or '')
            if ukey:
                units_by_wf_ukey.setdefault((wid, ukey), []).append(u)
                units_by_ukey.setdefault(ukey, []).append((wid, u))

    children_by_parent_wf: dict[str, list[str]] = {}
    children_by_unit_inst: dict[tuple[Any, ...], list[str]] = {}
    root_wids: list[str] = []
    for wid in wf_units:
        child_order = key_fn(wf_units[wid][0])
        pwid = parent_by_wid.get(wid)
        puk = parent_unit_by_wid.get(wid)
        if puk and pwid and pwid in wf_units and pwid != wid:
            cands = units_by_wf_ukey.get((pwid, puk))
            if cands:
                parent_u = _pick_parent_unit(cands, child_order, key_fn)
                children_by_unit_inst.setdefault(_unit_inst_key(parent_u), []).append(wid)
                continue
        elif puk:
            cands = [u for ow, u in units_by_ukey.get(puk, ()) if ow != wid]
            if cands:
                parent_u = _pick_parent_unit(cands, child_order, key_fn)
                children_by_unit_inst.setdefault(_unit_inst_key(parent_u), []).append(wid)
                continue
        if pwid and pwid in wf_units and pwid != wid:
            children_by_parent_wf.setdefault(pwid, []).append(wid)
            continue
        root_wids.append(wid)

    visited: set[str] = set()

    def _build_node(wid: str) -> dict[str, Any] | None:
        if wid in visited:
            return None
        visited.add(wid)

        timeline: list[tuple[tuple[int, int], int, str, Any]] = []
        for u in wf_units.get(wid, ()):
            timeline.append((key_fn(u), 0, 'unit', u))
        for cwid in children_by_parent_wf.get(wid, ()):
            c_items = wf_units.get(cwid)
            if c_items:
                timeline.append((key_fn(c_items[0]), 1, 'child_wf', cwid))
        timeline.sort(key=lambda item: (item[0], item[1]))

        entries: list[dict[str, Any]] = []
        spine: list[dict[str, Any]] = []
        for _, _, item_kind, payload in timeline:
            if item_kind == 'unit':
                u = payload
                unit_children: list[dict[str, Any]] = []
                for cwid in sorted(
                    children_by_unit_inst.get(_unit_inst_key(u), ()),
                    key=lambda cw: key_fn(wf_units[cw][0]),
                ):
                    cnode = _build_node(cwid)
                    if cnode is not None:
                        unit_children.append(cnode)
                entry: dict[str, Any] = {
                    'type': 'unit',
                    'unit': u,
                    'children': unit_children,
                    'entries': [],
                }
                puk = str(u.get('parent_unit_key') or '').strip()
                attached_idx: int | None = None
                if puk:
                    for i in range(len(spine) - 1, -1, -1):
                        if str(spine[i]['unit'].get('unit_key') or '') == puk:
                            attached_idx = i
                            break
                if attached_idx is not None:
                    spine[attached_idx]['entries'].append(entry)
                    spine = spine[:attached_idx + 1] + [entry]
                else:
                    entries.append(entry)
                    spine = [entry]
            else:
                cnode = _build_node(str(payload))
                if cnode is not None:
                    entries.append({
                        'type': 'workflow',
                        'workflow': cnode,
                    })
                    spine = []

        return {
            'workflow_id': wid,
            'entries': entries,
            'stats': _summarize_units(_collect_units_from_entries(entries)),
        }

    nodes: list[dict[str, Any]] = []
    for wid in sorted(
        (w for w in root_wids if wf_units.get(w)),
        key=lambda w: key_fn(wf_units[w][0]),
    ):
        node = _build_node(wid)
        if node is not None:
            nodes.append(node)
    return nodes


def build_workflow_tree_data(
    units: list[dict[str, Any]],
    *,
    active_keys: set[str],
    corpora: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Group *units* in DB insertion order per root workflow run."""
    if not units:
        return []

    order_key_fn = _make_order_key_fn(units)
    wf_buckets: dict[str, list[dict[str, Any]]] = {}
    ukeys_by_wf: dict[str, set[str]] = {}
    parent_by_wid: dict[str, str] = {}
    parent_unit_by_wid: dict[str, str] = {}
    unit_to_wf: dict[str, str] = {}

    ordered_units = sorted(units, key=order_key_fn)
    for u in ordered_units:
        wid = str(u.get('workflow_id') or '-')
        ukey = str(u.get('unit_key') or '')
        wf_buckets.setdefault(wid, []).append(u)
        if ukey:
            ukeys_by_wf.setdefault(wid, set()).add(ukey)
            if ukey not in unit_to_wf:
                unit_to_wf[ukey] = wid

    for u in ordered_units:
        wid = str(u.get('workflow_id') or '-')
        pwid = str(u.get('parent_workflow_id') or '').strip()
        if pwid and pwid != wid and wid not in parent_by_wid:
            parent_by_wid[wid] = pwid
        puk = str(u.get('parent_unit_key') or '').strip()
        if puk and puk not in ukeys_by_wf.get(wid, ()) and wid not in parent_unit_by_wid:
            parent_unit_by_wid[wid] = puk

    root_cache: dict[str, str] = {}

    def _resolve_root(wid: str) -> str:
        if wid in root_cache:
            return root_cache[wid]
        cur = wid
        seen = {cur}
        while True:
            pwid = parent_by_wid.get(cur)
            nxt = pwid if (pwid and pwid in wf_buckets and pwid not in seen) else None
            if nxt is None:
                puk = parent_unit_by_wid.get(cur)
                cand = unit_to_wf.get(puk) if puk else None
                if cand and cand in wf_buckets and cand not in seen:
                    nxt = cand
            if nxt is None:
                root_cache[wid] = cur
                return cur
            seen.add(nxt)
            cur = nxt

    root_groups: dict[str, list[dict[str, Any]]] = {}
    for wid, items in wf_buckets.items():
        root_groups.setdefault(_resolve_root(wid), []).extend(items)

    def _group_corpus(root_wid: str, g_units: list[dict[str, Any]]) -> str:
        ordered = sorted(g_units, key=order_key_fn)
        for u in ordered:
            if str(u.get('workflow_id') or '-') == root_wid:
                cn = str(u.get('corpus') or '').strip()
                if cn:
                    return cn
        for u in ordered:
            cn = str(u.get('corpus') or '').strip()
            if cn:
                return cn
        return ''

    sorted_roots = sorted(
        root_groups.items(),
        key=lambda kv: min((order_key_fn(u) for u in kv[1]), default=(1, 0)),
    )

    segments: list[tuple[str, list[tuple[str, list[dict[str, Any]]]]]] = []
    for root_wid, g_units in sorted_roots:
        cname = _group_corpus(root_wid, g_units)
        if segments and segments[-1][0] == cname:
            segments[-1][1].append((root_wid, list(g_units)))
        else:
            segments.append((cname, [(root_wid, list(g_units))]))

    corpora_map = corpora or {}
    seen_corpora: set[str] = set()
    result: list[dict[str, Any]] = []

    for cname, seg_runs in segments:
        if not cname:
            seg_units = sorted(
                (u for _, run_units in seg_runs for u in run_units),
                key=order_key_fn,
            )
            wf_nodes = _build_wf_nodes(seg_units, order_key_fn=order_key_fn)
            result.append({
                'corpus': '',
                'is_global': True,
                'is_reentry': False,
                'total': None,
                'stages': [],
                'workflows': wf_nodes,
                'stats': _summarize_units(seg_units),
            })
            continue

        c_info = corpora_map.get(cname)
        total = c_info.get('total') if isinstance(c_info, dict) else None

        stages: list[dict[str, Any]] = []
        corpus_units: list[dict[str, Any]] = []
        other_units: list[dict[str, Any]] = []
        for _, run_units in seg_runs:
            run_ordered = sorted(run_units, key=order_key_fn)
            stage_buckets: dict[str, list[dict[str, Any]]] = {st: [] for st in STAGE_ORDER}
            for u in run_ordered:
                stage = str(u.get('stage') or '').strip()
                if stage in stage_buckets:
                    stage_buckets[stage].append(u)
                else:
                    other_units.append(u)
            for stage in STAGE_ORDER:
                s_units = stage_buckets[stage]
                if s_units:
                    corpus_units.extend(s_units)
                    stages.append({
                        'stage': stage,
                        'workflows': _build_wf_nodes(s_units, order_key_fn=order_key_fn),
                        'stats': _summarize_units(s_units),
                    })

        is_reentry = cname in seen_corpora
        seen_corpora.add(cname)
        ordered_other = sorted(other_units, key=order_key_fn)
        other_wfs = (
            _build_wf_nodes(ordered_other, order_key_fn=order_key_fn)
            if ordered_other
            else []
        )
        if ordered_other:
            corpus_units.extend(ordered_other)
        result.append({
            'corpus': cname,
            'is_global': False,
            'is_reentry': is_reentry,
            'total': total,
            'stages': stages,
            'workflows': other_wfs,
            'stats': _summarize_units(corpus_units),
        })

    return result


def workflow_evidence(db_path: Path, run_id: str, since: str) -> dict[str, Any]:
    """Read the root exit and repository-wide unit outcomes during this run."""
    conn = _open_readonly(db_path)
    if conn is None:
        raise FileNotFoundError(db_path)
    try:
        exit_row = conn.execute(
            "SELECT result_json FROM units WHERE run_id=? AND kind='wf_exit' "
            "ORDER BY id DESC LIMIT 1", (run_id,),
        ).fetchone()
        outcomes = conn.execute(
            "SELECT outcome FROM units WHERE started>=? AND finished!='' "
            "AND kind NOT IN ('wf_enter','wf_exit') ORDER BY finished DESC,id DESC LIMIT 3",
            (since,),
        ).fetchall()
        fixes = conn.execute(
            "SELECT run_id, MAX(id) AS last_id, "
            "MAX(kind='et_commit_gap' AND git_commit!='') AS has_gap "
            "FROM units WHERE started>=? AND run_id!='' GROUP BY run_id "
            "HAVING MAX(kind='fix_begin') ORDER BY last_id DESC LIMIT 3", (since,),
        ).fetchall()
        return {
            'exit': _parse_json(exit_row[0]) if exit_row else None,
            'outcomes': [row[0] for row in outcomes],
            'fixes': [dict(row) for row in fixes],
        }
    finally:
        conn.close()
