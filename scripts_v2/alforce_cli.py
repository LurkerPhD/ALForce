#!/usr/bin/env python3
"""scripts_v2/alforce_cli.py — ALForce orchestration and domain-store CLI.

Named ``alforce_cli.py`` rather than ``alforce.py`` because ``scripts_v2/`` is
placed on ``sys.path`` ahead of ``src/``, where ``alforce/`` is the transpiler
package.

Subcommands (extensible for P2b/P3+):
  db import   Import existing todo_v2.yml and f2c_state.json files into state.db
  db export   Atomically export todo_v2.yml and/or f2c_state.json from state.db
  db check    Verify SQLite integrity, foreign keys, schema version, and export drift
  status      Print a one-shot status snapshot (text or --json) from state.db
  watch       Run the Rich Live read-only dashboard against state.db
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from edd import config, store, watch  # noqa: E402


def _open_store(db_arg: str | None) -> store.Store:
    return store.Store(Path(db_arg)) if db_arg else store.Store()


def _cmd_db_import(args: argparse.Namespace) -> int:
    explicit = bool(args.todo or args.state)
    todo_path = (Path(args.todo) if args.todo
                 else (None if explicit else config.PROJECT_ROOT / 'todo_v2.yml'))
    state_paths: list[Path] = [Path(p) for p in (args.state or [])]
    if not explicit:
        state_paths = sorted(config.PROJECT_ROOT.glob('build_*/f2c_state.json'))

    if args.corpus and len(state_paths) != 1:
        print('error: --corpus requires exactly one --state path', file=sys.stderr)
        return 2

    with _open_store(args.db) as s:
        if todo_path is not None and todo_path.exists():
            n_todo = s.import_todo(todo_path)
            print(f'imported todo: {n_todo} entries from {todo_path}')
        elif args.todo:
            print(f'error: todo file not found: {todo_path}', file=sys.stderr)
            return 1

        for sp in state_paths:
            if not sp.exists():
                print(f'error: state file not found: {sp}', file=sys.stderr)
                return 1
            corpus_name = args.corpus or store.corpus_name_for_state_path(sp)
            stems = s.import_f2c_state(sp, corpus=corpus_name)
            print(f'imported corpus {corpus_name}: {len(stems)} stems from {sp}')
    return 0


def _cmd_db_export(args: argparse.Namespace) -> int:
    export_all = bool(args.all or (not args.todo and not args.corpus))
    with _open_store(args.db) as s:
        if args.todo:
            todo_out = Path(args.todo)
            s.export_todo(todo_out)
            print(f'exported todo -> {todo_out}')
        elif export_all:
            todo_out = config.PROJECT_ROOT / 'todo_v2.yml'
            s.export_todo(todo_out)
            print(f'exported todo -> {todo_out}')

        if args.corpus:
            c_row = s.corpus.get(args.corpus)
            if c_row is None:
                print(f'error: corpus not found in store: {args.corpus}',
                      file=sys.stderr)
                return 1
            if args.state:
                out_path = Path(args.state)
            elif c_row['target_dir']:
                out_path = Path(c_row['target_dir']) / 'f2c_state.json'
            else:
                print(f'error: corpus {args.corpus} has no target_dir; pass --state',
                      file=sys.stderr)
                return 1
            s.export_f2c_state(args.corpus, out_path)
            print(f'exported corpus {args.corpus} -> {out_path}')
        elif export_all:
            for c_row in s.corpus.list_all():
                if not c_row['target_dir']:
                    continue
                out_path = Path(c_row['target_dir']) / 'f2c_state.json'
                s.export_f2c_state(c_row['name'], out_path)
                print(f"exported corpus {c_row['name']} -> {out_path}")
    return 0


def _cmd_db_check(args: argparse.Namespace) -> int:
    todo_path = (Path(args.todo) if args.todo
                 else config.PROJECT_ROOT / 'todo_v2.yml')
    state_map: dict[str, Path] | None = None
    if args.state:
        state_map = {}
        for raw in args.state:
            p = Path(raw)
            state_map[store.corpus_name_for_state_path(p)] = p

    with _open_store(args.db) as s:
        issues = s.check(
            todo_path=todo_path if todo_path.exists() or args.todo else None,
            state_paths=state_map,
        )
    if issues:
        for issue in issues:
            print(f'FAIL: {issue}', file=sys.stderr)
        return 1
    print('OK')
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    return watch.run_status(
        db_path=args.db,
        corpus=args.corpus,
        as_json=bool(args.as_json),
    )


def _cmd_watch(args: argparse.Namespace) -> int:
    return watch.run_watch(
        db_path=args.db,
        corpus=args.corpus,
        interval=float(args.interval),
        once=bool(args.once),
        lang=str(getattr(args, 'lang', 'zh')),
    )


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog='alforce',
        description='ALForce harness CLI',
    )
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_db = sub.add_parser('db', help='SQLite domain store maintenance')
    db_sub = p_db.add_subparsers(dest='db_cmd', required=True)

    p_imp = db_sub.add_parser('import', help='Import todo_v2.yml / f2c_state.json into state.db')
    p_imp.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_imp.add_argument('--todo', default=None, help='Path to todo_v2.yml')
    p_imp.add_argument('--state', action='append', default=[],
                       help='Path to f2c_state.json (repeatable)')
    p_imp.add_argument('--corpus', default=None,
                       help='Explicit corpus name (with single --state)')
    p_imp.set_defaults(func=_cmd_db_import)

    p_exp = db_sub.add_parser('export', help='Atomically export todo_v2.yml / f2c_state.json')
    p_exp.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_exp.add_argument('--todo', default=None, help='Output path for todo_v2.yml')
    p_exp.add_argument('--corpus', default=None, help='Corpus name to export')
    p_exp.add_argument('--state', default=None, help='Output path for f2c_state.json')
    p_exp.add_argument('--all', action='store_true',
                       help='Export todo_v2.yml and all corpora')
    p_exp.set_defaults(func=_cmd_db_export)

    p_chk = db_sub.add_parser('check', help='Verify store integrity and export consistency')
    p_chk.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_chk.add_argument('--todo', default=None, help='Path to todo_v2.yml to check')
    p_chk.add_argument('--state', action='append', default=[],
                       help='Path to f2c_state.json to check (repeatable)')
    p_chk.set_defaults(func=_cmd_db_check)

    p_st = sub.add_parser('status', help='Print a one-shot status snapshot from state.db')
    p_st.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_st.add_argument('--corpus', default=None, help='Filter stem summary to one corpus')
    p_st.add_argument('--json', dest='as_json', action='store_true',
                      help='Emit machine-readable JSON snapshot')
    p_st.set_defaults(func=_cmd_status)

    p_wt = sub.add_parser('watch', help='Live read-only Rich dashboard for state.db')
    p_wt.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_wt.add_argument('--corpus', default=None, help='Filter stem summary to one corpus')
    p_wt.add_argument('--interval', type=float, default=1.0,
                      help='Refresh interval in seconds (default: 1.0)')
    p_wt.add_argument('--once', action='store_true',
                      help='Render a single frame and exit')
    p_wt.add_argument('--lang', choices=('zh', 'en'), default='zh',
                      help='Initial dashboard language (toggle live with l key)')
    p_wt.set_defaults(func=_cmd_watch)

    from orch.cli import register_orch_subcommands
    register_orch_subcommands(sub)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    sys.exit(main())
