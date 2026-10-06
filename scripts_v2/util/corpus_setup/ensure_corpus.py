#!/usr/bin/env python3
"""Make a corpus COMPLETE — its checkout, its protocol, its one-time patches.

Run by the flow before a corpus's build, EVERY time (see
``edd/config.run_setup_if_needed``), so it must be cheap when there is
nothing to do: every step checks for its own target first and a corpus that
is already complete pays a handful of ``stat`` calls.

The corpus's one-time infrastructure is the PROTOCOL's ``prepare`` list — not
a copy kept here.  That list is what the onboarding flow established and
proved, each op carries its own ``check`` (so it is applied AT MOST ONCE),
and reading it is what makes this script generic: it names no corpus and
carries no patch.

Order, and why:

  1. **protocol present?**  Then the corpus has been onboarded here and its
     patches are known — go straight to step 3.  The onboarding tool is NOT
     called, which is the point: a protocol in this view is the durable
     record, and re-deriving it every run would both be slow and throw away
     the proof behind it.
  2. **checkout present?**  If not, and the protocol is ALSO absent, the
     corpus has never been onboarded in this view: fetch the source, then
     hand off to the onboarding tool (which captures protocol + plan).
     Fetching alone cannot produce a protocol.
  3. **apply ``prepare``** — each op checks itself, so a second call is a
     no-op.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

#: scripts_v2/util/corpus_setup/ensure_corpus.py -> the checkout root.
ROOT = Path(__file__).resolve().parents[3]


def _run(line: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(line, shell=True, cwd=str(cwd),
                          capture_output=True, text=True)


def _prepare_done(op: dict, base: Path) -> bool:
    """Whether a prepare op is already applied, by its own ``check``.

    Same contract the onboarding flow uses (``fetch._prepare_done``): a
    ``check`` is a shell line that exits 0 when the op is done, or a
    ``{path, exists}`` predicate.  An op with no check would run every time,
    so the protocol refuses one — see ``Protocol.problems``.
    """
    check = op.get('check')
    if not check:
        return False
    if isinstance(check, str):
        return _run(check, base).returncode == 0
    if check.get('shell'):
        return _run(check['shell'], base).returncode == 0
    p = base / str(check.get('path', ''))
    exists = p.exists()
    return exists if check.get('exists', True) else not exists


def _apply_prepare(protocol: dict, base: Path) -> int:
    for op in protocol.get('prepare') or ():
        if _prepare_done(op, base):
            continue
        print(f'  prepare[{op.get("op")}]: {op["run"]}')
        r = _run(op['run'], base)
        if r.returncode:
            print(f'  prepare[{op.get("op")}] FAILED (exit {r.returncode})\n'
                  f'{r.stdout}{r.stderr}', file=sys.stderr)
            return r.returncode
    return 0


def _fetch(desc: dict, checkout: Path) -> int:
    """Clone the corpus's own checkout, submodules and all.

    Only reached when the protocol is present and the checkout is not — a
    checkout the flow deleted, not a corpus it never onboarded.  Submodules
    come with it because the BUILD needs them and a protocol does not record
    them: `fetch` in the onboarding flow puts them in before anything is
    read, and a checkout without them is a build that fails in the middle.
    """
    if not desc.get('source'):
        print(f'  {checkout} is absent and the descriptor names no source',
              file=sys.stderr)
        return 1
    checkout.parent.mkdir(parents=True, exist_ok=True)
    print(f'  fetching {desc["source"]} -> {checkout}')
    r = _run(f'git clone --depth 1 --recurse-submodules {desc["source"]} '
             f'{checkout.name}', checkout.parent)
    if r.returncode:
        print(f'  fetch FAILED (exit {r.returncode})\n{r.stdout}{r.stderr}',
              file=sys.stderr)
    return r.returncode


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--descriptor', required=True,
                    help='the corpus descriptor (source url + where it lives)')
    args = ap.parse_args(argv)

    desc = json.loads(Path(args.descriptor).read_text(encoding='utf-8'))
    folder = (ROOT / desc['corpus_folder']).resolve()
    proto_file = folder / 'protocol.json'
    checkout = folder / desc['checkout'] if desc.get('checkout') else None

    # 1: the protocol is the durable record.  Its absence is the ONLY case
    # that needs the onboarding tool, and that is a long agent-driven proof,
    # not something to guess at here — so it is named rather than attempted.
    if not proto_file.is_file():
        print(f'  {proto_file} is absent, so this corpus has not been '
              f'onboarded in this view; run the onboarding flow for '
              f'{desc.get("source", "?")} (it captures the protocol this '
              f'flow reads)', file=sys.stderr)
        return 1

    # 2: a checkout the flow deleted, with the protocol still here — fetch it
    # back.  (A corpus never onboarded has neither, and was refused above.)
    if checkout is not None and not checkout.is_dir():
        rc = _fetch(desc, checkout)
        if rc:
            return rc

    # 3: the one-time infrastructure, from the protocol that recorded it.
    # Run in the CHECKOUT, not the numbered folder: a prepare op's paths are
    # relative to the tree the build runs in (NASTRAN's `source/mis/Makefile`),
    # which is where the onboarding flow ran them too (`fetch.native`'s cwd).
    protocol = json.loads(proto_file.read_text(encoding='utf-8'))
    base = checkout if checkout is not None else folder
    return _apply_prepare(protocol, base)



if __name__ == '__main__':
    raise SystemExit(main())
