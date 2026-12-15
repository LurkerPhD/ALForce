#!/usr/bin/env python3
"""scripts_v2/alforce_cli.py — ALForce orchestration and domain-store CLI.

Named ``alforce_cli.py`` rather than ``alforce.py`` because ``scripts_v2/`` is
placed on ``sys.path`` ahead of ``src/``, where ``alforce/`` is the transpiler
package.

Subcommands (extensible for P2b/P3+):
  db check    Verify SQLite integrity, foreign keys, and schema version
  status      Print a one-shot status snapshot (text or --json) from state.db
  watch       Run the Rich Live read-only dashboard against state.db
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from edd import store, watch  # noqa: E402


def _open_store(db_arg: str | None) -> store.Store:
    return store.Store(Path(db_arg)) if db_arg else store.Store()


def _cmd_db_init(args: argparse.Namespace) -> int:
    """Start a new history without importing prior runs as crashed units."""
    from git_utils import git_head
    from edd.config import PROJECT_ROOT

    root = Path(args.repo_root).resolve() if args.repo_root else PROJECT_ROOT
    path = Path(args.db).resolve() if args.db else store.db_path_for_repo(root)
    head = git_head(root)
    if not head or head == 'HEAD':
        print('Cannot initialize without a committed repository HEAD', file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        print(f'Refusing to overwrite {path}', file=sys.stderr)
        return 1
    with store.Store(path) as db:
        db.meta.set('history_base', head)
    print(f'Initialized {path} at {head}')
    return 0


def _cmd_db_check(args: argparse.Namespace) -> int:
    with _open_store(args.db) as s:
        issues = s.check()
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


def _cmd_schedule(args: argparse.Namespace) -> int:
    from edd import config, patrol
    try:
        return patrol.schedule(config.PROJECT_ROOT, args.workflow_id, args.run_id, args.once)
    except KeyboardInterrupt:
        return 130


def _cmd_supervise(args: argparse.Namespace) -> int:
    from edd import config, webprogress
    rows = webprogress.discover_supervise_corpora(
        config.PROJECT_ROOT,
        db_path=args.db,
    )
    for row in rows:
        lines_str = '' if row['lines'] is None else str(row['lines'])
        print(f"{row['name']}|{row['target_dir']}|{lines_str}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog='alforce',
        description='ALForce harness CLI',
    )
    sub = ap.add_subparsers(dest='cmd', required=True)

    p_db = sub.add_parser('db', help='SQLite domain store maintenance')
    db_sub = p_db.add_subparsers(dest='db_cmd', required=True)

    p_init = db_sub.add_parser('init', help='Create an empty store anchored at current HEAD')
    p_init.add_argument('--repo-root', help='Git checkout owning the new store')
    p_init.add_argument('--db', help='Path to new SQLite state.db')
    p_init.set_defaults(func=_cmd_db_init)

    p_chk = db_sub.add_parser('check', help='Verify SQLite store integrity')
    p_chk.add_argument('--db', default=None, help='Path to SQLite state.db')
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

    from uuid import UUID
    p_schedule = sub.add_parser('schedule', help='Audit a local Temporal run every five minutes')
    p_schedule.add_argument('workflow_id')
    p_schedule.add_argument('run_id', type=lambda value: str(UUID(value)))
    p_schedule.add_argument('--once', action='store_true', help='Record one sample and exit')
    p_schedule.set_defaults(func=_cmd_schedule)

    p_sup = sub.add_parser('supervise', help='Emit supervise page corpus discovery & line counts')
    p_sup.add_argument('--db', default=None, help='Path to SQLite state.db')
    p_sup.add_argument('--discover', action='store_true',
                       help='Print name|target_dir|lines for each corpus with progress_graph.json')
    p_sup.set_defaults(func=_cmd_supervise)

    from orch.cli import register_orch_subcommands
    register_orch_subcommands(sub)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == '__main__':
    sys.exit(main())
