#!/usr/bin/env python3
"""Build a coverage-backed source-function -> regression-stem index."""
from __future__ import annotations

import argparse
import ast
import concurrent.futures
import contextlib
import difflib
from functools import lru_cache
import hashlib
import importlib
import io
import json
import multiprocessing
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / 'scripts_v2'
sys.path.insert(0, str(SCRIPTS))
from edd import runner  # noqa: E402
from build_test_suites import _source_files  # noqa: E402

DB_PATH = ROOT / 'tests' / 'cache' / 'impact_index.sqlite'
SCHEMA_VERSION = '2'

DEFAULT_CORE_UPGRADE_FILES = {
    'src/alforce/passes/pipeline_def.py',
    'src/alforce/cpp_ir/emitter.py',
    'src/alforce/runtime/common.h',
}
DEFAULT_RUNTIME_FAMILY: dict[str, str] = {}


def load_impact_policy(suites: Path, *, root: Path | None = None) -> tuple[set[str], dict[str, str]]:
    repo = ROOT if root is None else root
    policy_path = suites / 'impact_policy.json'
    core = set(DEFAULT_CORE_UPGRADE_FILES)
    runtime = dict(DEFAULT_RUNTIME_FAMILY)
    if not policy_path.exists():
        return core, runtime
    policy = json.loads(policy_path.read_text())
    if not isinstance(policy, dict):
        raise ValueError('impact policy must be a JSON object')
    core_paths = policy.get('core_upgrade_files', [])
    families = policy.get('runtime_family', {})
    if not isinstance(core_paths, list) or not all(isinstance(p, str) for p in core_paths):
        raise ValueError('core_upgrade_files must be a list of paths')
    if not isinstance(families, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in families.items()):
        raise ValueError('runtime_family must map header names to family names')
    for rel in core_paths:
        if not (repo / rel).is_file():
            raise FileNotFoundError(repo / rel)
        core.add(rel)
    for header, family in families.items():
        if Path(header).name != header or Path(family).name != family or not family:
            raise ValueError('runtime header and family must be plain names')
        if not (repo / 'src' / 'alforce' / 'runtime' / header).is_file():
            raise FileNotFoundError(repo / 'src' / 'alforce' / 'runtime' / header)
        if not (suites / 'families' / f'{family}.txt').is_file():
            raise FileNotFoundError(suites / 'families' / f'{family}.txt')
        runtime[header] = family
    return core, runtime


_WORKER_STATE: dict = {}


def _is_docstring_stmt(node: ast.stmt) -> bool:
    return (isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str))


def _function_body_spans(tree: ast.AST) -> list[tuple[int, int, str]]:
    """Return (start, end, qualname) covering only executable function bodies.

    Excluding ``def`` header, decorator, and leading docstring lines prevents
    module-import time from attributing untouched functions to every test.
    """
    spans: list[tuple[int, int, str]] = []

    def visit(node: ast.AST, prefix: str = '') -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f'{prefix}.{child.name}' if prefix else child.name
                body = list(child.body)
                if body and _is_docstring_stmt(body[0]):
                    body = body[1:]
                if body:
                    start = body[0].lineno
                    end = getattr(body[-1], 'end_lineno', body[-1].lineno)
                    spans.append((start, end, name))
                visit(child, name)
            elif isinstance(child, ast.ClassDef):
                name = f'{prefix}.{child.name}' if prefix else child.name
                visit(child, name)
            else:
                visit(child, prefix)

    visit(tree)
    return spans


def _function_full_spans(tree: ast.AST) -> list[tuple[int, int, str]]:
    """Return (start, end, qualname) including decorators and def signatures."""
    spans: list[tuple[int, int, str]] = []

    def visit(node: ast.AST, prefix: str = '') -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f'{prefix}.{child.name}' if prefix else child.name
                dec_lines = [d.lineno for d in child.decorator_list]
                start = min([child.lineno, *dec_lines])
                end = getattr(child, 'end_lineno', child.lineno)
                spans.append((start, end, name))
                visit(child, name)
            elif isinstance(child, ast.ClassDef):
                name = f'{prefix}.{child.name}' if prefix else child.name
                visit(child, name)
            else:
                visit(child, prefix)

    visit(tree)
    return spans


@lru_cache(maxsize=256)
def _body_spans_for_source(source: str) -> tuple[tuple[int, int, str], ...]:
    return tuple(_function_body_spans(ast.parse(source)))


@lru_cache(maxsize=256)
def _full_spans_for_source(source: str) -> tuple[tuple[int, int, str], ...]:
    return tuple(_function_full_spans(ast.parse(source)))


def _map_lines(spans: tuple[tuple[int, int, str], ...],
               lines: set[int]) -> set[str]:
    found = set()
    for line in lines:
        matches = [(end - start, name) for start, end, name in spans
                   if start <= line <= end]
        found.add(min(matches)[1] if matches else '<module>')
    return found


def qualnames_for_lines(source: str, lines: set[int]) -> set[str]:
    """Map executed coverage lines to their innermost function body."""
    return _map_lines(_body_spans_for_source(source), lines)


def changed_qualnames(old_source: str, new_source: str) -> set[str]:
    """Return functions touched by a line diff, including decorators/signatures."""
    old_lines = old_source.splitlines()
    new_lines = new_source.splitlines()
    old_changed: set[int] = set()
    new_changed: set[int] = set()
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            a=old_lines, b=new_lines, autojunk=False).get_opcodes():
        if tag == 'equal':
            continue
        old_changed.update(range(i1 + 1, i2 + 1))
        new_changed.update(range(j1 + 1, j2 + 1))
    names = set()
    if old_changed:
        names.update(_map_lines(_full_spans_for_source(old_source), old_changed))
    if new_changed:
        names.update(_map_lines(_full_spans_for_source(new_source), new_changed))
    if not names:
        names.add('<module>')
    return names


def _git_text(rev: str, relpath: str) -> str:
    result = subprocess.run(['git', 'show', f'{rev}:{relpath}'], cwd=ROOT,
                            capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else ''


def _git_src_digest(rev: str = 'HEAD', root: Path | None = None) -> str:
    """Hash all tracked src/**/*.py blob OIDs at git revision *rev*."""
    repo = root or ROOT
    out = subprocess.run(
        ['git', 'ls-tree', '-r', '--full-tree', '-z', rev, '--', 'src'],
        cwd=repo, check=True, capture_output=True).stdout
    entries = []
    for rec in out.split(b'\0'):
        if not rec or b'\t' not in rec:
            continue
        meta_b, path_b = rec.split(b'\t', 1)
        path = path_b.decode()
        if path.endswith('.py'):
            blob_sha = meta_b.decode().split()[-1]
            entries.append(f'{path}:{blob_sha}')
    entries.sort()
    return hashlib.sha256('\n'.join(entries).encode()).hexdigest()


def affected_selection(base: str = 'HEAD', db_path: Path = DB_PATH,
                       suites: Path = ROOT / 'tests' / 'suites') -> tuple[list[str], str]:
    """Select exact covered stems, upgrading uncertain changes to core."""
    core_files, runtime_family = load_impact_policy(suites, root=ROOT)
    changed = subprocess.run(
        ['git', 'diff', '--name-only', '-z', base, '--', 'src'], cwd=ROOT,
        check=True, capture_output=True).stdout.decode().split('\0')
    paths = {name for name in changed if name}
    untracked = subprocess.run(
        ['git', 'ls-files', '--others', '--exclude-standard', '-z', '--', 'src'],
        cwd=ROOT, check=True, capture_output=True).stdout.decode().split('\0')
    paths.update(name for name in untracked if name)
    if not paths:
        return [], 'no src changes'

    if any(path in core_files for path in paths):
        return _read_manifest(suites / 'core.txt'), 'core: core framework file changed'

    if any(path.startswith('src/alforce/runtime/') and Path(path).name not in runtime_family
           for path in paths):
        return _read_manifest(suites / 'core.txt'), 'core: unmapped runtime header changed'

    if not db_path.is_file():
        raise RuntimeError('impact index is missing, partial, or stale; rebuild it '
                           'with scripts_v2/build_impact_index.py')
    db = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        meta = dict(db.execute('SELECT key,value FROM meta'))
        if (meta.get('schema_version') != SCHEMA_VERSION
                or meta.get('scope') != 'complete'
                or meta.get('base_src_digest') != _git_src_digest(base, ROOT)
                or meta.get('inventory_digest') != _inventory_digest(_tracked_tests())):
            raise RuntimeError('impact index is missing, partial, or stale; rebuild it '
                               'with scripts_v2/build_impact_index.py')
        indexed = {stem for (stem,) in db.execute('SELECT name FROM stems')}
        failed = {stem for (stem,) in db.execute(
            "SELECT name FROM stems WHERE status='error'")}
        selected: set[str] = set()
        uncertain = False
        for relpath in sorted(paths):
            path = ROOT / relpath
            if relpath.startswith('src/alforce/runtime/'):
                family = runtime_family.get(path.name)
                if family is None:
                    uncertain = True
                    continue
                selected.update(_read_manifest(suites / 'families' / f'{family}.txt'))
                continue
            if path.suffix != '.py' or not path.is_file():
                uncertain = True
                continue
            old_source = _git_text(base, relpath)
            new_source = path.read_text(errors='replace')
            names = changed_qualnames(old_source, new_source)
            if '<module>' in names:
                uncertain = True
                continue
            for qualname in names:
                selected.update(stem for (stem,) in db.execute(
                    'SELECT s.name FROM impact i '
                    'JOIN funcs f ON f.id = i.func_id '
                    'JOIN files fl ON fl.id = f.file_id '
                    'JOIN stems s ON s.id = i.stem_id '
                    'WHERE fl.path=? AND f.qualname=?',
                    (relpath, qualname)))
    except sqlite3.Error as exc:
        raise RuntimeError(f'impact index unreadable or stale: {exc}') from exc
    finally:
        db.close()

    if uncertain or not selected:
        return _read_manifest(suites / 'core.txt'), (
            'core: module-level, unindexed, or unmapped change')
    selected.update(failed)
    selected.update(set(_tracked_tests()) - indexed)
    return sorted(selected), 'coverage-index function selection'


def _read_manifest(path: Path) -> list[str]:
    if not path.is_file():
        raise FileNotFoundError(f'missing required suite manifest: {path}')
    return [line.strip() for line in path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith('#')]


def _case_sources(stem: str) -> list[Path]:
    paths = _source_files(stem)
    root = runner.TEST_DIR
    multi_check = root / 'codegen_check_multi' / stem / 'f2c_check.txt'
    if multi_check.is_file():
        rels = [line.strip() for line in multi_check.read_text().splitlines()
                if line.strip() and not line.lstrip().startswith('#')]
        paths = [multi_check.parent / rel for rel in rels
                 if (multi_check.parent / rel).is_file()]
    convert_list = root / 'e2e_multi' / stem / 'f2c_convert.txt'
    if convert_list.is_file():
        names = {line.strip() for line in convert_list.read_text().splitlines()
                 if line.strip() and not line.lstrip().startswith('#')}
        if names:
            paths = [path for path in paths if path.name in names]
    return sorted({p.resolve() for p in paths if p.is_file()})


def _suite_input_hash(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(str(path.relative_to(runner.TEST_DIR)).encode())
        digest.update(b'\0')
        digest.update(path.read_bytes())
        digest.update(b'\0')
        matrix = Path(str(path) + '.branch')
        if matrix.is_file():
            digest.update(matrix.read_bytes())
    return digest.hexdigest()


def _inventory_digest(inventory: dict[str, tuple[list[Path], str]]) -> str:
    digest = hashlib.sha256()
    for stem, (_, content_hash) in sorted(inventory.items()):
        digest.update(stem.encode())
        digest.update(b'\0')
        digest.update(content_hash.encode())
        digest.update(b'\0')
    return digest.hexdigest()


def _tracked_tests() -> dict[str, tuple[list[Path], str]]:
    result = {}
    for stem in runner.discover_tests():
        paths = _case_sources(stem)
        if paths:
            result[stem] = (paths, _suite_input_hash(paths))
    return result


def _pipeline_args(stem: str, sources: list[Path], work: Path,
                   output: Path) -> list[str]:
    root = runner.TEST_DIR
    args = ['run_pipeline.py', *(str(path) for path in sources),
            '--work-dir', str(work), '--output-dir', str(output),
            '--force', '--quiet', '--fc', 'gfortran', '--finit-local-zero',
            '--include-dir', str(root), '--include-dir', str(root / 'e2e_single'),
            '--include-dir', str(root / 'include')]
    for local in (root / 'e2e_multi' / stem / 'include',
                  root / 'e2e_multi' / stem / 'inc'):
        if local.is_dir():
            args.extend(['--include-dir', str(local)])
    if any('NEEDS_FNO_AUTOMATIC' in path.read_text(errors='replace')
           for path in sources):
        args.append('--fno-automatic')
    return args


def _init_worker(src_root_str: str) -> None:
    """Import src pipeline modules once per worker before coverage starts."""
    import coverage

    src_root = Path(src_root_str).resolve()
    pkg_parent = str(src_root / 'src')
    if pkg_parent not in sys.path:
        sys.path.insert(0, pkg_parent)
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))

    pipeline_mod = importlib.import_module('alforce.pipeline')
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
    cov = coverage.Coverage(branch=False, source=[str(src_root / 'src' / 'alforce')], data_file=None)
    _WORKER_STATE.clear()
    _WORKER_STATE.update({
        'src_root': src_root,
        'pipeline_mod': pipeline_mod,
        'cov': cov,
        'runner_root': ROOT,
    })


def _measure_case(payload: tuple[str, list[str]]) -> tuple:
    """Run one conversion in-process under coverage without import pollution."""
    stem, source_names = payload
    sources = [Path(name) for name in source_names]
    state = _WORKER_STATE
    src_root: Path = state['src_root']
    pipeline_mod = state['pipeline_mod']
    cov = state['cov']

    with tempfile.TemporaryDirectory(prefix='impact-') as td:
        case_dir = Path(td)
        work, output = case_dir / 'work', case_dir / 'out'
        cov.erase()
        old_argv = sys.argv
        sys.argv = _pipeline_args(stem, sources, work, output)
        rc = 0
        err_msg = ''
        cov.start()
        try:
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                pipeline_mod.main()
        except SystemExit as exc:
            rc = int(exc.code) if isinstance(exc.code, int) else (1 if exc.code else 0)
        except Exception as exc:
            rc = 1
            err_msg = f'{type(exc).__name__}: {exc}'
        finally:
            cov.stop()
            sys.argv = old_argv
            pipeline_mod._IN_PROCESS_RESULTS.clear()

        if rc != 0:
            detail = err_msg or f'exit code {rc}'
            return stem, [], f'coverage conversion failed: {detail}'

        data = cov.get_data()
        functions: set[tuple[str, str]] = set()
        for filename in data.measured_files():
            resolved = Path(filename).resolve()
            if not resolved.is_relative_to(src_root / 'src' / 'alforce') or not resolved.is_file():
                continue
            lines = set(data.lines(filename) or ())
            if not lines:
                continue
            rel = resolved.relative_to(src_root).as_posix()
            source = resolved.read_text(errors='replace')
            for qualname in qualnames_for_lines(source, lines):
                if qualname != '<module>':
                    functions.add((rel, qualname))
        if not functions:
            return stem, [], 'coverage recorded no src functions'
        return stem, sorted(functions), ''


def _initialize(db: sqlite3.Connection) -> None:
    db.executescript('''
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL);
        CREATE TABLE IF NOT EXISTS funcs(
            id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, qualname TEXT NOT NULL,
            UNIQUE(file_id, qualname));
        CREATE TABLE IF NOT EXISTS stems(
            id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
            content_hash TEXT NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS impact(
            func_id INTEGER NOT NULL, stem_id INTEGER NOT NULL,
            PRIMARY KEY(func_id, stem_id)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS impact_by_stem ON impact(stem_id);
    ''')


def _store_case(db: sqlite3.Connection, stem: str, digest: str,
                measured: tuple,
                file_cache: dict[str, int] | None = None,
                func_cache: dict[tuple[str, str], int] | None = None) -> None:
    _, functions, detail = measured
    status = 'error' if detail else 'indexed'
    db.execute('''INSERT INTO stems(name, content_hash, status, detail)
                  VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET
                  content_hash=excluded.content_hash, status=excluded.status,
                  detail=excluded.detail''', (stem, digest, status, detail))
    stem_id = db.execute('SELECT id FROM stems WHERE name=?', (stem,)).fetchone()[0]
    db.execute('DELETE FROM impact WHERE stem_id=?', (stem_id,))
    func_ids = []
    for path, qualname in functions:
        f_id = file_cache.get(path) if file_cache is not None else None
        if f_id is None:
            db.execute('INSERT OR IGNORE INTO files(path) VALUES(?)', (path,))
            f_id = db.execute('SELECT id FROM files WHERE path=?', (path,)).fetchone()[0]
            if file_cache is not None:
                file_cache[path] = f_id
        fn_id = func_cache.get((path, qualname)) if func_cache is not None else None
        if fn_id is None:
            db.execute('INSERT OR IGNORE INTO funcs(file_id, qualname) VALUES(?,?)',
                       (f_id, qualname))
            fn_id = db.execute(
                'SELECT id FROM funcs WHERE file_id=? AND qualname=?',
                (f_id, qualname)).fetchone()[0]
            if func_cache is not None:
                func_cache[(path, qualname)] = fn_id
        func_ids.append((fn_id, stem_id))
    if func_ids:
        db.executemany('INSERT OR IGNORE INTO impact(func_id, stem_id) VALUES(?,?)',
                       func_ids)


def _prepare_clean_src_root(rev: str) -> tuple[Path, Path | None]:
    """Return a clean source tree for *rev* (exporting src/ if dirty or non-HEAD)."""
    resolved_rev = subprocess.run(
        ['git', 'rev-parse', rev], cwd=ROOT, check=True, text=True,
        capture_output=True).stdout.strip()
    head_rev = subprocess.run(
        ['git', 'rev-parse', 'HEAD'], cwd=ROOT, check=True, text=True,
        capture_output=True).stdout.strip()
    dirty_src = subprocess.run(
        ['git', 'status', '--porcelain', '--', 'src'], cwd=ROOT,
        check=True, text=True, capture_output=True).stdout.strip()
    if resolved_rev == head_rev and not dirty_src:
        return ROOT, None

    temp_root = Path(tempfile.mkdtemp(prefix='alforce-src-export-'))
    archive = subprocess.run(
        ['git', 'archive', '--format=tar', resolved_rev, 'src'],
        cwd=ROOT, check=True, capture_output=True).stdout
    subprocess.run(['tar', '-xf', '-'], cwd=temp_root, input=archive, check=True)
    if (ROOT / 'ALCorpora').exists():
        os.symlink(ROOT / 'ALCorpora', temp_root / 'ALCorpora')
    return temp_root, temp_root


def build_index(db_path: Path = DB_PATH, jobs: int | None = None,
                rev: str = 'HEAD') -> tuple[int, int]:
    return _build_index(db_path=db_path, jobs=jobs, rev=rev)


def _schema_is_v2(db: sqlite3.Connection) -> bool:
    tables = {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'meta', 'files', 'funcs', 'stems', 'impact'} <= tables:
        return False
    row = db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    return row is not None and row[0] == SCHEMA_VERSION


def _build_index(db_path: Path = DB_PATH, jobs: int | None = None,
                 stems: set[str] | None = None, rev: str = 'HEAD') -> tuple[int, int]:
    runner.set_test_dir(None)
    all_inventory = _tracked_tests()
    inventory_digest = _inventory_digest(all_inventory)
    if stems is not None:
        missing = stems - set(all_inventory)
        if missing:
            raise ValueError('unknown stems: ' + ', '.join(sorted(missing)))
        inventory = {stem: all_inventory[stem] for stem in sorted(stems)}
    else:
        inventory = all_inventory

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        probe = sqlite3.connect(db_path)
        keep_existing = _schema_is_v2(probe)
        probe.close()
        if not keep_existing:
            db_path.unlink()

    db = sqlite3.connect(db_path)
    _initialize(db)
    old_src = db.execute("SELECT value FROM meta WHERE key='base_src_digest'").fetchone()
    old_scope = db.execute("SELECT value FROM meta WHERE key='scope'").fetchone()
    base_src_digest = _git_src_digest(rev, ROOT)
    full = stems is None and (old_src is None or old_src[0] != base_src_digest
                              or old_scope is None or old_scope[0] != 'complete')
    old_inputs = {name: (digest, status) for name, digest, status in
                  db.execute('SELECT name, content_hash, status FROM stems')}
    selected = {stem: value for stem, value in inventory.items()
                if full or old_inputs.get(stem, (None, None))[0] != value[1]
                or old_inputs.get(stem, (None, None))[1] != 'indexed'}
    removed = set(old_inputs) - set(all_inventory) if stems is None else set()
    db.close()

    src_root, cleanup_dir = _prepare_clean_src_root(rev)
    errors = 0
    db = None
    try:
        payloads = [(stem, [str(p) for p in paths])
                    for stem, (paths, _) in selected.items()]
        with concurrent.futures.ProcessPoolExecutor(
                max_workers=jobs,
                mp_context=multiprocessing.get_context('spawn'),
                initializer=_init_worker,
                initargs=(str(src_root),),
                max_tasks_per_child=200) as pool:
            measured_cases = pool.map(_measure_case, payloads, chunksize=4)
            db = sqlite3.connect(db_path)
            _initialize(db)
            file_cache = dict(db.execute('SELECT path, id FROM files'))
            func_cache = {(path, qname): fn_id for fn_id, path, qname in db.execute(
                'SELECT f.id, fl.path, f.qualname FROM funcs f JOIN files fl ON fl.id=f.file_id')}
            for stem in removed:
                row = db.execute('SELECT id FROM stems WHERE name=?', (stem,)).fetchone()
                if row is not None:
                    db.execute('DELETE FROM impact WHERE stem_id=?', (row[0],))
                    db.execute('DELETE FROM stems WHERE id=?', (row[0],))
            for measured in measured_cases:
                stem = measured[0]
                digest = inventory[stem][1]
                if measured[2]:
                    errors += 1
                    print(f'INDEX_ERROR {stem}: {measured[2]}', file=sys.stderr)
                _store_case(db, stem, digest, measured, file_cache, func_cache)
        db.execute(
            "DELETE FROM stems WHERE id NOT IN (SELECT DISTINCT stem_id FROM impact) "
            "AND status='indexed'")
        resolved_rev = subprocess.run(
            ['git', 'rev-parse', rev], cwd=ROOT, check=True, text=True,
            capture_output=True).stdout.strip()
        for key, value in {
            'schema_version': SCHEMA_VERSION,
            'base_src_digest': base_src_digest,
            'inventory_digest': inventory_digest,
            'scope': 'complete' if stems is None else 'partial',
            'git_rev': resolved_rev,
            'generated_at': str(int(time.time())),
            'discovered_with_sources': str(len(all_inventory)),
            'indexed': str(db.execute(
                "SELECT COUNT(*) FROM stems WHERE status='indexed'").fetchone()[0]),
            'errors': str(db.execute(
                "SELECT COUNT(*) FROM stems WHERE status='error'").fetchone()[0]),
        }.items():
            db.execute('INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE '
                       'SET value=excluded.value', (key, value))
        db.commit()
        db.execute('VACUUM')
    finally:
        if db is not None:
            db.close()
        if cleanup_dir is not None:
            shutil.rmtree(cleanup_dir, ignore_errors=True)
    return len(selected), errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-j', '--jobs', type=int, default=None)
    parser.add_argument('--db', type=Path, default=DB_PATH)
    parser.add_argument('--rev', default='HEAD',
                        help='git revision of src/ to index (default: HEAD)')
    parser.add_argument('--stem', action='append', default=None,
                        help='index selected stems only (marks the database partial)')
    args = parser.parse_args()
    count, errors = _build_index(args.db, args.jobs,
                                 set(args.stem) if args.stem else None,
                                 rev=args.rev)
    print(f'processed {count} test stems; coverage errors: {errors}; '
          f'index: {args.db}')
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
