#!/usr/bin/env python3
"""Build reproducible milestone-unlock manifests and master-backed core suite."""
from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import csv
import importlib
import io
import json
import math
import multiprocessing
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts_v2'))
from edd import runner  # noqa: E402


FAMILY_ORDER = (
    'M5_scalar_ctrl_array',
    'M6a_proc_def',
    'M6b_call_stmtfunc',
    'M5e_module_use',
    'M6c_interface_entry_bindc',
    'M7_derived_alloc_oop',
    'M8_storage_common_equiv',
    'M9_io_construct_omp',
)
FAMILIES = (*FAMILY_ORDER, 'M10_branch_matrix')
_FAMILY_RANK = {name: idx for idx, name in enumerate(FAMILY_ORDER)}

# Lexical fallback patterns used ONLY when raw source cannot parse cleanly (e.g.,
# mid-construct preprocessor conditionals) or for attributes omitted from AST.
PATTERNS = {
    'M5_scalar_ctrl_array': re.compile(
        r'\b(if|do|select\s+case|goto|cycle|exit|return|dimension|'
        r'integer|real|logical|character|complex|double\s+precision|'
        r'double\s+complex|print|write)\b', re.I),
    'M6a_proc_def': re.compile(
        r'^\s*(?:recursive\s+|pure\s+|elemental\s+)*'
        r'(?:subroutine|function)\b', re.I | re.M),
    'M6b_call_stmtfunc': re.compile(r'\bcall\b', re.I),
    'M5e_module_use': re.compile(
        r'^\s*(?:module\s+(?!procedure)|submodule\b|use\b|block\b|import\b)',
        re.I | re.M),
    'M6c_interface_entry_bindc': re.compile(
        r'\b(interface|entry|bind\s*\(|procedure\s*\(|elemental|generic\b)\b',
        re.I),
    'M7_derived_alloc_oop': re.compile(
        r'\b(type\s*(?:,\s*[^:()\n]*)?::|type\s*\(|allocatable|pointer|target\b|'
        r'class\s*\(|select\s+type|extends\b|final\b|operator\s*\(|'
        r'assignment\s*\()', re.I),
    'M8_storage_common_equiv': re.compile(
        r'\b(save|data|common|equivalence|block\s+data|cray\s+pointer)\b', re.I),
    'M9_io_construct_omp': re.compile(
        r'\b(read\s*\(|read\s*\*|open\s*\(|close\s*\(|rewind\b|backspace\b|'
        r'endfile\b|inquire\s*\(|format\s*\(|namelist\b|where\s*\(|forall\s*\(|'
        r'do\s+concurrent|associate\s*\(|select\s+rank|enum\b|omp\s+\w+|'
        r'iostat\s*=|iomsg\s*=|err\s*=|end\s*=|advance\s*=)', re.I),
}

_M5_BASIC_UNITS = frozenset({'*', 6, None, ''})
_FORTRAN_LITERALS = re.compile(r"'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"")
_BRANCH_WORKER_STATE: dict = {}


def _fortran_code(text: str, *, fixed_format: bool = False) -> str:
    """Remove string literals and Fortran comments from source text."""
    cleaned = _FORTRAN_LITERALS.sub(' ', text)
    if fixed_format:
        cleaned = re.sub(r'^[cC*!].*$', '', cleaned, flags=re.M)
    return re.sub(r'!.*$', '', cleaned, flags=re.M)


def _strip_all_comments(sources: list[str], is_free_list: list[bool]) -> str:
    return '\n'.join(
        _fortran_code(src, fixed_format=not free)
        for src, free in zip(sources, is_free_list))


def _scan_ast_capabilities(parsed_units: list[dict], required: set[str]) -> bool:
    """Walk parsed unit dicts and record required milestone capabilities."""
    from alforce.ast_nodes import NodeType
    from alforce.intrinsics import INTRINSIC_NAMES

    node_names: set[str] = set()
    declared_indexed: set[str] = set()
    called_names: set[str] = set()
    external_names: set[str] = set()
    stack: list[object] = list(parsed_units)
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            node_type = current.get('node_type')
            try:
                nt_name = NodeType(node_type).name
                node_names.add(nt_name)
            except (TypeError, ValueError):
                nt_name = ''

            if nt_name == 'DECLARATION':
                has_dim = bool(current.get('dimension'))
                var_type = str(current.get('var_type') or '').upper()
                is_char = var_type.startswith('CHARACTER')
                for var in current.get('variables') or ():
                    if isinstance(var, dict) and var.get('name'):
                        if var_type == 'EXTERNAL' or any(str(attr).upper() == 'EXTERNAL' for attr in current.get('attributes') or ()):
                            external_names.add(str(var['name']).upper())
                        if has_dim or var.get('dimension') or is_char:
                            declared_indexed.add(str(var['name']).lower())
                for attr in current.get('attributes') or ():
                    up = str(attr).upper()
                    if 'ALLOCATABLE' in up or 'POINTER' in up or 'TARGET' in up:
                        required.add('M7_derived_alloc_oop')
                    elif 'SAVE' in up:
                        required.add('M8_storage_common_equiv')
                    elif up in ('PUBLIC', 'PRIVATE', 'PROTECTED'):
                        required.add('M5e_module_use')
                    elif any(tok in up for tok in ('INTENT', 'OPTIONAL', 'VALUE')):
                        required.add('M6a_proc_def')
                if current.get('is_polymorphic'):
                    required.add('M7_derived_alloc_oop')
                if var_type.startswith('TYPE(') or var_type.startswith('CLASS('):
                    required.add('M7_derived_alloc_oop')

            elif nt_name in ('SUBROUTINE', 'FUNCTION'):
                required.add('M6a_proc_def')
                attrs = ' '.join(str(a).upper() for a in (current.get('attributes') or ()))
                if 'ELEMENTAL' in attrs or 'BIND(' in attrs:
                    required.add('M6c_interface_entry_bindc')

            elif nt_name in ('WRITE', 'PRINT'):
                io_type = str(current.get('io_type') or nt_name).upper()
                if io_type == 'PRINT':
                    if (current.get('fmt_label') or current.get('nml_group')
                            or current.get('internal_file')):
                        required.add('M9_io_construct_omp')
                    else:
                        required.add('M5_scalar_ctrl_array')
                else:
                    unit = current.get('unit')
                    basic_unit = isinstance(unit, (str, int, type(None))) and unit in _M5_BASIC_UNITS
                    if (not basic_unit
                            or current.get('internal_file')
                            or current.get('fmt_label')
                            or current.get('fmt_expr') is not None
                            or current.get('nml_group')
                            or current.get('iostat_var')
                            or current.get('iomsg_var')
                            or current.get('end_label')
                            or current.get('err_label')
                            or current.get('eor_label')
                            or current.get('rec') is not None
                            or current.get('pos') is not None
                            or current.get('advance')
                            or current.get('size_out_var')):
                        required.add('M9_io_construct_omp')
                    else:
                        required.add('M5_scalar_ctrl_array')

            elif nt_name in ('FUNCTION_CALL', 'INTRINSIC_CALL'):
                fn_upper = str(current.get('name') or '').upper()
                if fn_upper:
                    called_names.add(fn_upper)

            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)

    for fn_upper in called_names:
        if fn_upper in external_names:
            required.add('M6b_call_stmtfunc')
        elif fn_upper in {'ALLOCATED', 'ASSOCIATED', 'SAME_TYPE_AS', 'EXTENDS_TYPE_OF', 'MOVE_ALLOC'}:
            required.add('M7_derived_alloc_oop')
        elif fn_upper in {'IS_IOSTAT_END', 'IS_IOSTAT_EOR'}:
            required.add('M9_io_construct_omp')
        elif fn_upper in (INTRINSIC_NAMES | {'POPPAR', 'SHIFTA'}) or fn_upper.lower() in declared_indexed:
            required.add('M5_scalar_ctrl_array')
        else:
            required.add('M6b_call_stmtfunc')

    if node_names & {'DECLARATION', 'ASSIGNMENT', 'IF_BLOCK', 'DO_LOOP',
                     'DO_WHILE', 'SELECT_CASE', 'GOTO', 'COMPUTED_GOTO',
                     'ARITHMETIC_IF', 'STOP', 'PAUSE', 'CONTINUE', 'CYCLE',
                     'EXIT', 'RETURN', 'PROGRAM', 'ARRAY_REF'}:
        required.add('M5_scalar_ctrl_array')
    if node_names & {'CALL'}:
        required.add('M6b_call_stmtfunc')
    if node_names & {'MODULE', 'SUBMODULE', 'USE', 'BLOCK_CONSTRUCT'}:
        required.add('M5e_module_use')
    if node_names & {'INTERFACE', 'ENTRY'}:
        required.add('M6c_interface_entry_bindc')
    if node_names & {'TYPE_DECLARATION', 'STRUCTURE_DECLARATION', 'ALLOCATE',
                     'DEALLOCATE', 'NULLIFY', 'SELECT_TYPE', 'MEMBER_ACCESS'}:
        required.add('M7_derived_alloc_oop')
    if node_names & {'DATA', 'BLOCK_DATA'}:
        required.add('M8_storage_common_equiv')
    if node_names & {'READ', 'OPEN', 'CLOSE', 'REWIND', 'BACKSPACE',
                     'ENDFILE', 'INQUIRE', 'FORMAT', 'WHERE', 'FORALL',
                     'ASSIGNED_GOTO', 'ASSOCIATE_CONSTRUCT', 'OMP_DIRECTIVE'}:
        required.add('M9_io_construct_omp')
    return bool(node_names)


def classify_sources(stem: str, sources: list[str], *,
                     has_branch: bool = False,
                     paths: list[Path] | None = None) -> set[str]:
    """Return {highest_unlock_family} plus optional orthogonal M10_branch_matrix."""
    if not sources:
        return set()

    from alforce.pipeline_utils import is_free_format
    from alforce.steps.step3_parse import parse_file

    is_free_list = []
    filenames = []
    for idx, source in enumerate(sources):
        path = paths[idx] if paths and idx < len(paths) else None
        fixed_tag = 'NEEDS_FIXED_FORMAT' in source
        free = (is_free_format(str(path)) if path is not None else True) and not fixed_tag
        is_free_list.append(free)
        filenames.append(path.name if path is not None else f'{stem}.{"f90" if free else "f"}')

    text = _strip_all_comments(sources, is_free_list)
    required: set[str] = set()
    parsed_units: list[dict] = []
    all_parsed = True
    for source, fname, free in zip(sources, filenames, is_free_list):
        parsed = parse_file(source, fname, free_format=free)
        if parsed.get('status') == 'ok':
            parsed_units.extend(parsed.get('units', []))
        else:
            all_parsed = False

    if parsed_units:
        _scan_ast_capabilities(parsed_units, required)

    # Always scan attribute keywords not reflected in AST (e.g., SAVE/COMMON/
    # EQUIVALENCE statements or pointer/allocatable modifiers); only apply broad
    # CALL/IO/proc fallback regexes if any unit failed raw parsing (e.g. #ifdef).
    for family in ('M5e_module_use', 'M6c_interface_entry_bindc',
                   'M7_derived_alloc_oop', 'M8_storage_common_equiv',
                   'M9_io_construct_omp'):
        if PATTERNS[family].search(text):
            required.add(family)
    if 'NEEDS_FNO_AUTOMATIC' in '\n'.join(sources):
        required.add('M8_storage_common_equiv')
    if not all_parsed:
        for family in ('M5_scalar_ctrl_array', 'M6a_proc_def', 'M6b_call_stmtfunc'):
            if PATTERNS[family].search(text):
                required.add(family)
    if re.search(r'(?i)(?:\bnamelist\s*/|\bcommon\s*/|\bequivalence\s*\(|\bsave\b)', text):
        if re.search(r'(?i)\bnamelist\s*/', text):
            required.add('M9_io_construct_omp')
        else:
            required.add('M8_storage_common_equiv')
    if re.search(r'(?i)\bdo\s+concurrent\b|\bselect\s+rank\b|\bassociate\s*\(', text):
        required.add('M9_io_construct_omp')
    if not required:
        required.add('M5_scalar_ctrl_array')

    highest = max(required, key=_FAMILY_RANK.__getitem__)
    result = {highest}
    if (has_branch
            or re.search(r'^\s*#\s*(if|ifdef|ifndef)\b', '\n'.join(sources), re.M)):
        result.add('M10_branch_matrix')
    return result


def _source_files(stem: str) -> list[Path]:
    root = runner.TEST_DIR
    found: set[Path] = set()
    for dirname in ('e2e_single', 'codegen_check'):
        folder = root / dirname
        if folder.is_dir():
            found.update(p for p in folder.glob(stem + '.*')
                         if p.suffix.lower() in runner.FORTRAN_EXTS)
    for dirname in ('e2e_multi', 'codegen_check_multi', 'e2e_gen'):
        folder = root / dirname / stem
        if folder.is_dir():
            found.update(p for p in folder.rglob('*')
                         if p.is_file() and p.suffix.lower()
                         in runner.FORTRAN_EXTS)
    return sorted(found)


def build_manifests() -> dict[str, list[str]]:
    manifests = {name: [] for name in FAMILIES}
    for stem in runner.discover_tests():
        paths = _source_files(stem)
        sources = [path.read_text(errors='replace') for path in paths]
        has_branch = any(Path(str(path) + '.branch').is_file()
                         for path in paths)
        for family in classify_sources(stem, sources,
                                       has_branch=has_branch, paths=paths):
            manifests[family].append(stem)
    return {name: sorted(set(stems)) for name, stems in manifests.items()}


def write_manifests(out: Path, manifests: dict[str, list[str]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for family, stems in manifests.items():
        target = out / f'{family}.txt'
        target.write_text(''.join(f'{stem}\n' for stem in stems))


def greedy_set_cover(coverage: dict[str, set[object]], *,
                     target_ratio: float = 0.98) -> list[str]:
    """Choose stems covering the target with a lazy bitset greedy pass."""
    universe = set().union(*coverage.values()) if coverage else set()
    if not universe:
        raise ValueError('coverage set is empty; cannot construct core suite')
    item_indices = {item: index for index, item in enumerate(universe)}
    candidates = {}
    for stem, items in coverage.items():
        mask = 0
        for item in items:
            mask |= 1 << item_indices[item]
        candidates[stem] = mask
    return _greedy_bitset_cover(candidates, len(universe), target_ratio)


def _greedy_bitset_cover(candidates: dict[str, int], universe_size: int,
                         target_ratio: float) -> list[str]:
    target = math.ceil(universe_size * target_ratio)
    if universe_size <= 0:
        raise ValueError('coverage set is empty; cannot construct core suite')
    stems = list(candidates)
    masks = [candidates[stem] for stem in stems]
    scores = [mask.bit_count() for mask in masks]
    buckets: list[set[int]] = [set() for _ in range(universe_size + 1)]
    inverted: list[list[int]] = [[] for _ in range(universe_size)]
    for index, (stem, mask, score) in enumerate(zip(stems, masks, scores)):
        buckets[score].add(index)
        rest = mask
        while rest:
            bit_mask = rest & -rest
            inverted[bit_mask.bit_length() - 1].append(index)
            rest ^= bit_mask
    active = bytearray(b'\x01') * len(stems)
    covered = 0
    selected = []
    max_score = max(scores, default=0)
    while covered.bit_count() < target:
        while max_score and not buckets[max_score]:
            max_score -= 1
        if max_score == 0:
            raise ValueError(f'cannot cover {target - covered.bit_count()} '
                             'remaining coverage items')
        chosen = max(buckets[max_score], key=stems.__getitem__)
        buckets[max_score].remove(chosen)
        active[chosen] = 0
        selected.append(stems[chosen])
        newly_covered = masks[chosen] & ~covered
        covered |= masks[chosen]
        while newly_covered:
            bit_mask = newly_covered & -newly_covered
            bit = bit_mask.bit_length() - 1
            for index in inverted[bit]:
                if active[index]:
                    old_score = scores[index]
                    buckets[old_score].remove(index)
                    scores[index] = old_score - 1
                    buckets[old_score - 1].add(index)
            newly_covered ^= bit_mask
    return selected


def _intrinsic_coverage(sources: dict[str, str], names: set[str]) \
        -> dict[str, set[str]]:
    """Find inventory intrinsic calls with one compiled regex per inventory."""
    if not names:
        return {}
    pattern = re.compile(r'\b([A-Za-z][A-Za-z0-9_]*)\s*\(')
    coverage = {}
    for stem, text in sources.items():
        found = {match.group(1).upper() for match in
                 pattern.finditer(_fortran_code(text))
                 if match.group(1).upper() in names}
        if found:
            coverage[stem] = found
    return coverage


def _matrix_matches(text: str, patterns: list[re.Pattern]) -> bool:
    """A matrix row may require one regex and any number of extra predicates."""
    return all(pattern.search(text) for pattern in patterns)


def _common_blacklist() -> set[str]:
    bl_path = runner.BLACKLIST_PATH
    if not bl_path.is_file():
        return set()
    data = json.loads(bl_path.read_text())
    return set(data.get('common', []))


def _init_branch_worker(src_root_str: str) -> None:
    import coverage

    src_root = Path(src_root_str).resolve()
    for mod_key in [k for k in sys.modules if k == 'alforce' or k.startswith('alforce.')]:
        sys.modules.pop(mod_key, None)
    pkg_parent = src_root / 'src'
    for p in (str(src_root), str(pkg_parent)):
        while p in sys.path:
            sys.path.remove(p)
    sys.path.insert(0, str(src_root))
    sys.path.insert(0, str(pkg_parent))
    importlib.invalidate_caches()

    pipeline_mod = importlib.import_module('alforce.pipeline')
    if not Path(pipeline_mod.__file__).resolve().is_relative_to(pkg_parent / 'alforce'):
        raise RuntimeError(f'expected alforce.pipeline under {pkg_parent}, got {pipeline_mod.__file__}')
    step3_mod = importlib.import_module('alforce.steps.step3_parse')
    for _, mod_name in pipeline_mod.STEPS:
        importlib.import_module(mod_name)

    orig_run_parse = step3_mod.run_parse
    step3_mod.run_parse = (
        lambda work_dir, force=False, jobs=0: orig_run_parse(work_dir, force=force, jobs=1))

    orig_sub_run = subprocess.run

    def inproc_step_run(cmd, *args, **kwargs):
        if isinstance(cmd, (list, tuple)) and len(cmd) >= 2 and str(cmd[1]).endswith('.py'):
            script_path = Path(cmd[1]).resolve()
            parts = script_path.parts
            if 'alforce' in parts and 'steps' in parts:
                idx = parts.index('alforce')
                mod = importlib.import_module('.'.join(parts[idx:])[:-3])
                old_argv = sys.argv
                sys.argv = [str(script_path), *[str(x) for x in cmd[2:]]]
                rc = 0
                try:
                    mod.main()
                except SystemExit as exc:
                    rc = int(exc.code) if isinstance(exc.code, int) else (1 if exc.code else 0)
                finally:
                    sys.argv = old_argv
                return subprocess.CompletedProcess(cmd, rc)
        return orig_sub_run(cmd, *args, **kwargs)

    pipeline_mod.subprocess.run = inproc_step_run
    cov = coverage.Coverage(branch=True, source=[str(src_root / 'src' / 'alforce')], data_file=None)
    _BRANCH_WORKER_STATE.clear()
    _BRANCH_WORKER_STATE.update({
        'src_root': src_root,
        'pipeline_mod': pipeline_mod,
        'cov': cov,
    })


def _collect_one_branch_case(payload: tuple[str, list[str]]) -> tuple[str, list[tuple[str, int, int]], bool]:
    stem, source_names = payload
    sources = [Path(name) for name in source_names]
    state = _BRANCH_WORKER_STATE
    src_root: Path = state['src_root']
    pipeline_mod = state['pipeline_mod']
    cov = state['cov']
    root = runner.TEST_DIR

    args = ['run_pipeline.py', *(str(p) for p in sources),
            '--force', '--quiet', '--fc', 'gfortran', '--finit-local-zero',
            '--include-dir', str(root), '--include-dir', str(root / 'e2e_single'),
            '--include-dir', str(root / 'include')]
    for local in (root / 'e2e_multi' / stem / 'include',
                  root / 'e2e_multi' / stem / 'inc'):
        if local.is_dir():
            args.extend(['--include-dir', str(local)])
    if any('NEEDS_FNO_AUTOMATIC' in p.read_text(errors='replace') for p in sources):
        args.append('--fno-automatic')

    with tempfile.TemporaryDirectory(prefix='corecov-') as td:
        work, output = Path(td) / 'work', Path(td) / 'out'
        cov.erase()
        old_argv = sys.argv
        sys.argv = [*args, '--work-dir', str(work), '--output-dir', str(output)]
        rc = 0
        cov.start()
        try:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                pipeline_mod.main()
        except SystemExit as exc:
            rc = int(exc.code) if isinstance(exc.code, int) else (1 if exc.code else 0)
        except Exception:
            rc = 1
        finally:
            cov.stop()
            sys.argv = old_argv
            pipeline_mod._IN_PROCESS_RESULTS.clear()

        arcs: list[tuple[str, int, int]] = []
        data = cov.get_data()
        for filename in data.measured_files():
            resolved = Path(filename).resolve()
            if not resolved.is_relative_to(src_root / 'src' / 'alforce') or not resolved.is_file():
                continue
            file_arcs = data.arcs(filename)
            if not file_arcs:
                continue
            rel = resolved.relative_to(src_root).as_posix()
            for start, end in file_arcs:
                arcs.append((rel, start, end))
        return stem, arcs, rc != 0


def collect_branch_coverage(rev: str = 'HEAD',
                            source_root: Path | None = None,
                            jobs: int | None = None) \
        -> tuple[dict[str, set[tuple[str, int, int]]], set[str], set[str], str]:
    """Collect full-pipeline branch arcs at *rev* (e.g. master 5f9125154)."""
    from build_impact_index import _tracked_tests

    resolved_rev = subprocess.run(
        ['git', 'rev-parse', rev], cwd=ROOT, check=True, text=True,
        capture_output=True).stdout.strip()
    cleanup_dir: Path | None = None
    if source_root is not None and (source_root / 'src').is_dir():
        use_root = source_root.resolve()
    else:
        cleanup_dir = Path(tempfile.mkdtemp(prefix='alforce-master-cov-'))
        archive = subprocess.run(
            ['git', 'archive', '--format=tar', resolved_rev, 'src'],
            cwd=ROOT, check=True, capture_output=True).stdout
        subprocess.run(['tar', '-xf', '-'], cwd=cleanup_dir, input=archive, check=True)
        if (ROOT / 'ALCorpora').exists():
            os.symlink(ROOT / 'ALCorpora', cleanup_dir / 'ALCorpora')
        use_root = cleanup_dir

    blacklisted = _common_blacklist()
    tracked = {stem: paths for stem, (paths, _) in _tracked_tests().items()
               if stem not in blacklisted}
    payloads = [(stem, [str(p) for p in paths])
                for stem, paths in sorted(tracked.items())]
    coverage_map: dict[str, set[tuple[str, int, int]]] = {}
    error_stems: set[str] = set()
    try:
        with concurrent.futures.ProcessPoolExecutor(
                max_workers=jobs,
                mp_context=multiprocessing.get_context('spawn'),
                initializer=_init_branch_worker,
                initargs=(str(use_root),),
                max_tasks_per_child=200) as pool:
            for stem, arcs, failed in pool.map(_collect_one_branch_case, payloads, chunksize=4):
                if failed or not arcs:
                    error_stems.add(stem)
                else:
                    coverage_map[stem] = set(arcs)
    finally:
        if cleanup_dir is not None:
            shutil.rmtree(cleanup_dir, ignore_errors=True)
    if not coverage_map:
        raise RuntimeError(f'branch coverage collection produced 0 indexed stems from {use_root}')
    return coverage_map, error_stems, set(), resolved_rev


def _load_branch_db(db_path: Path) -> tuple[dict[str, set[tuple[str, int, int]]], set[str], set[str], str]:
    conn = sqlite3.connect(db_path)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'branch_coverage' not in tables:
            raise ValueError('sqlite missing branch_coverage table')
        cov: dict[str, set[tuple[str, int, int]]] = {}
        for stem, src_file, start, end in conn.execute(
                'SELECT test_stem, src_file, from_line, to_line FROM branch_coverage'):
            cov.setdefault(stem, set()).add((src_file, start, end))
        errors = {stem for (stem,) in conn.execute(
            "SELECT test_stem FROM test_inputs WHERE status='error'")}
        meta = dict(conn.execute('SELECT key, value FROM meta'))
        rev = meta.get('git_rev', 'sqlite')
        return cov, errors, set(), rev
    finally:
        conn.close()


def build_core_suite(db_path: Path | None, output: Path,
                     matrix_path: Path | None = None,
                     target_ratio: float = 0.99,
                     *,
                     coverage_data: tuple | None = None,
                     rev: str = 'HEAD',
                     source_root: Path | None = None,
                     jobs: int | None = None,
                     inventory_path: Path | None = None) -> dict:
    """Combine full-pipeline greedy branch coverage, distinct semantic floors, and risk stems."""
    if matrix_path is None:
        default_matrix = ROOT / 'tests' / 'suites' / 'semantic_assertion_matrix.tsv'
        matrix_path = default_matrix if default_matrix.is_file() else None
    if matrix_path is not None and not matrix_path.is_file():
        raise FileNotFoundError(matrix_path)
    if inventory_path is not None and not inventory_path.is_file():
        raise FileNotFoundError(inventory_path)
    started = time.monotonic()

    def mark(stage: str) -> None:
        print(f'[core] {stage}: {time.monotonic() - started:.1f}s',
              file=sys.stderr, flush=True)

    if coverage_data is not None:
        raw_cov, coverage_errors, unindexed, cov_rev = coverage_data
    elif db_path is not None and db_path.is_file():
        try:
            raw_cov, coverage_errors, unindexed, cov_rev = _load_branch_db(db_path)
        except ValueError:
            raw_cov, coverage_errors, unindexed, cov_rev = collect_branch_coverage(
                rev=rev, source_root=source_root, jobs=jobs)
    else:
        raw_cov, coverage_errors, unindexed, cov_rev = collect_branch_coverage(
            rev=rev, source_root=source_root, jobs=jobs)

    blacklisted = _common_blacklist()
    raw_cov = {stem: arcs for stem, arcs in raw_cov.items() if stem not in blacklisted}
    coverage_errors = set(coverage_errors) - blacklisted
    unindexed = set(unindexed) - blacklisted

    branch_ids = {
        arc: index
        for index, arc in enumerate(sorted(set().union(*raw_cov.values())))
    } if raw_cov else {}
    mark(f'loaded {len(branch_ids)} distinct branch arcs from rev {cov_rev[:12]}')

    bitmap_size = (len(branch_ids) + 7) // 8
    branch_bytes: dict[str, bytearray] = {}
    for stem, arcs in raw_cov.items():
        bitmap = bytearray(bitmap_size)
        for arc in arcs:
            bit = branch_ids[arc]
            bitmap[bit >> 3] |= 1 << (bit & 7)
        branch_bytes[stem] = bitmap
    branch_coverage = {
        stem: int.from_bytes(bitmap, 'little')
        for stem, bitmap in branch_bytes.items()
    }
    coverage_selected = set(_greedy_bitset_cover(
        branch_coverage, len(branch_ids), target_ratio)) if branch_ids else set()
    mark(f'greedy selected {len(coverage_selected)} stems')

    from alforce.pipeline_utils import is_free_format

    all_discovered = set(runner.discover_tests())
    discovered = all_discovered - blacklisted
    sources: dict[str, str] = {}
    branch_sidecar: set[str] = set()
    for stem in sorted(discovered):
        if runner.classify_test(stem) not in ('e2e_single', 'e2e_multi'):
            continue
        paths = _source_files(stem)
        if not paths:
            continue
        chunks = []
        for path in paths:
            raw_text = path.read_text(errors='replace')
            free = is_free_format(str(path)) and 'NEEDS_FIXED_FORMAT' not in raw_text
            chunks.append(_fortran_code(raw_text, fixed_format=not free))
        sources[stem] = '\n'.join(chunks)
        if any(Path(str(path) + '.branch').is_file() for path in paths):
            branch_sidecar.add(stem)
    mark(f'loaded source text for {len(sources)} stems')

    matrix_selected: dict[str, str] = {}
    used_semantic_stems: set[str] = set()
    if matrix_path is not None:
        with matrix_path.open(newline='') as f:
            rows = csv.DictReader(f, delimiter='\t')
            for row in rows:
                dimension, family = row['dimension'], row['family']
                if family not in FAMILIES:
                    raise ValueError(f'unknown family in semantic matrix: {family}')
                patterns = [re.compile(row['pattern'], re.I | re.S)]
                patterns.extend(re.compile(pattern, re.I | re.S)
                                for pattern in json.loads(row.get('all_patterns') or '[]'))
                candidates = {stem for stem, text in sources.items()
                              if _matrix_matches(text, patterns)
                              and (not row.get('branch_sidecar')
                                   or row['branch_sidecar'] != 'required'
                                   or stem in branch_sidecar)}
                if not candidates:
                    raise ValueError(f'semantic matrix dimension has no candidate: '
                                     f'{dimension}')
                fresh = candidates - used_semantic_stems
                pool = fresh or candidates
                chosen = max(pool, key=lambda stem: (branch_coverage.get(stem, 0).bit_count(),
                                                     stem))
                matrix_selected[dimension] = chosen
                used_semantic_stems.add(chosen)
    mark(f'matched {len(matrix_selected)} semantic dimensions ({len(used_semantic_stems)} distinct stems)')

    from alforce.intrinsics import INTRINSIC_NAMES
    if inventory_path is None:
        intrinsic_names = set(INTRINSIC_NAMES)
    else:
        with inventory_path.open(newline='') as f:
            inventory = list(csv.DictReader(f, delimiter='\t'))
        intrinsic_names = {row['rule_or_name'].upper() for row in inventory
                           if row['category'] == 'intrinsic' and row['rule_or_name']}
    intrinsic_coverage = _intrinsic_coverage(sources, intrinsic_names)
    intrinsic_selected = set()
    intrinsic_universe = set().union(*intrinsic_coverage.values()) \
        if intrinsic_coverage else set()
    if intrinsic_universe:
        intrinsic_selected.update(greedy_set_cover(
            intrinsic_coverage, target_ratio=0.95))
    mark(f'matched {len(intrinsic_universe)} inventory intrinsics')

    policy_path = output.parent / 'impact_policy.json'
    if not policy_path.exists():
        policy_path = ROOT / 'tests' / 'suites' / 'impact_policy.json'
    policy = json.loads(policy_path.read_text()) if policy_path.exists() else {}
    pinned_values = policy.get('pinned_high_risk', [])
    prefix_values = policy.get('high_risk_prefixes', [])
    if not isinstance(pinned_values, list) or not all(isinstance(v, str) for v in pinned_values):
        raise ValueError('pinned_high_risk must be a list of stems')
    if not isinstance(prefix_values, list) or not all(isinstance(v, str) and v for v in prefix_values):
        raise ValueError('high_risk_prefixes must be a list of nonempty strings')
    pinned = set(pinned_values)
    missing_pinned = pinned - all_discovered
    if missing_pinned:
        raise ValueError('unknown pinned_high_risk stems: ' + ', '.join(sorted(missing_pinned)))
    prefixes = tuple(prefix_values)
    high_risk = {stem for stem in discovered
                 if stem in pinned or stem.startswith(prefixes)}
    core = (coverage_selected | set(matrix_selected.values())
            | intrinsic_selected | high_risk | coverage_errors | unindexed) - blacklisted
    if not core <= discovered:
        raise ValueError('core construction selected undiscovered stems')
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(''.join(f'{stem}\n' for stem in sorted(core)))
    covered_mask = 0
    for stem in coverage_selected:
        covered_mask |= branch_coverage[stem]
    report = {
        'coverage_source_rev': cov_rev,
        'branch_universe': len(branch_ids),
        'branch_target_ratio': target_ratio,
        'branch_greedy_stems': len(coverage_selected),
        'branch_covered_by_greedy': covered_mask.bit_count(),
        'branch_coverage_ratio': (
            covered_mask.bit_count() / len(branch_ids) if branch_ids else 0.0),
        'intrinsic_inventory_observed': len(intrinsic_universe),
        'intrinsic_stems': len(intrinsic_selected),
        'semantic_dimensions': matrix_selected,
        'semantic_stems': len(used_semantic_stems),
        'high_risk_stems': len(high_risk),
        'coverage_error_stems': len(coverage_errors),
        'unindexed_source_stems': len(unindexed),
        'core_stems': len(core),
    }
    output.with_name('core-coverage.json').write_text(
        json.dumps(report, indent=2, sort_keys=True) + '\n')
    mark(f'wrote {len(core)} core stems')
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path,
                        default=ROOT / 'tests' / 'suites' / 'families')
    parser.add_argument('--core', action='store_true',
                        help='build core.txt from full-pipeline branch coverage')
    parser.add_argument('--db', type=Path, default=None,
                        help='optional legacy sqlite containing branch_coverage table')
    parser.add_argument('--rev', default='HEAD',
                        help='git revision to collect branch coverage from (default: HEAD)')
    parser.add_argument('--inventory', type=Path, default=None)
    parser.add_argument('--matrix', type=Path, default=None)
    parser.add_argument('--source-root', type=Path, default=None,
                        help='optional pre-exported tree matching --rev')
    parser.add_argument('-j', '--jobs', type=int, default=None)
    parser.add_argument('--branch-target', type=float, default=0.99)
    args = parser.parse_args()
    runner.set_test_dir(None)
    if args.core:
        output = args.output
        if output == ROOT / 'tests' / 'suites' / 'families':
            output = ROOT / 'tests' / 'suites' / 'core.txt'
        report = build_core_suite(
            args.db, output, matrix_path=args.matrix, inventory_path=args.inventory,
            target_ratio=args.branch_target,
            rev=args.rev, source_root=args.source_root, jobs=args.jobs)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    manifests = build_manifests()
    write_manifests(args.output, manifests)
    print(f'wrote {len(manifests)} family manifests under {args.output}')
    for family, stems in manifests.items():
        print(f'{family}: {len(stems)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
