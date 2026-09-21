#!/usr/bin/env python3
"""Onboard a Fortran corpus: read a protocol out of its own build.

The mechanical half of the `onboard-corpus` skill, and the ONLY place a
corpus's build system is ever inspected.  It runs once per corpus; after it,
the flow owns the corpus's build entirely and nothing here is looked at
again.

Two things it refuses to do:

* guess.  ``extract_protocol`` reads through the build system's own
  subtools and raises with the specific gap when the build cannot be
  expressed as a protocol.  A refusal is a finding to record, never
  something to work around by hand-editing a protocol -- one that merely
  looks right fails inside a build, far from the cause.
* write a config it cannot read back.  A corpus config carries more than its
  build (the benchmark script, the pipeline arguments, the module
  directories), so this MERGES rather than replaces.  Overwriting would look
  like it worked -- the build is generic now, so nothing complains -- while
  the corpus quietly lost the wiring that feeds the correctness signal.

Exit status is the answer: 0 proven, 1 refused or not proven, 2 usage.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from scripts_v2.onboard.extract import (  # noqa: E402
    ExtractionError, extract_protocol,
)


def _parse(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('build_tree',
                    help='the directory the build system runs in — the tree '
                         'it left behind, which is what the protocol is read '
                         'back out of')
    ap.add_argument('--tree-root', default=None,
                    help='what ${TREE} denotes (default: the build tree\'s '
                         'parent, which is where a CMake out-of-source build '
                         'puts a corpus\'s sources)')
    ap.add_argument('--out', default=None,
                    help='where to write the protocol (default: '
                         '<tree-root>/protocol_fortran.json)')
    ap.add_argument('--config', default=None,
                    help='corpus config to MERGE the protocol path into')
    ap.add_argument('--comment', default='')
    ap.add_argument('--project-root', default=None,
                    help="the project's own checkout, when it is not the "
                         "build tree's neighbour.  Read to learn which "
                         "directories the project VENDORED (its "
                         "'.gitmodules'), so a corpus vendored together with "
                         "the libraries it links does not convert them.")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = _parse(argv if argv is not None else sys.argv[1:])
    tree = Path(args.build_tree).resolve()
    root = Path(args.tree_root).resolve() if args.tree_root else tree.parent

    # NO CHECK HERE for a particular build system.  Which trees can be read
    # is the extractor's to know, and a second opinion in the entry point
    # would be a list of magic file names that goes stale the first time a
    # build system is added -- while looking authoritative the whole time.
    # The extractor refuses with the gap named, which is the useful answer.
    print(f'extracting a protocol from {tree} ...')
    try:
        proto = extract_protocol(tree, tree_root=root, comment=args.comment,
                                 project_root=args.project_root)
    except ExtractionError as exc:
        print(f'REFUSED: {exc}', file=sys.stderr)
        print('Record the gap and fix the extraction.  Do NOT hand-edit a '
              'protocol: one that merely looks right fails far from here.',
              file=sys.stderr)
        return 1

    problems = proto.problems()
    if problems:
        print(f'REFUSED: the protocol has {len(problems)} problem(s):',
              file=sys.stderr)
        for w in problems[:20]:
            print(f'  - {w}', file=sys.stderr)
        return 1

    variants: dict = {}
    for e in proto.compilation:
        variants[e.variant] = variants.get(e.variant, 0) + 1
    print(f'  {len(proto.compilation)} units {variants}, '
          f'{len(proto.generated_inputs)} generated sources, '
          f'{len(proto.products)} products, 0 problems')

    out = Path(args.out) if args.out else root / 'protocol_fortran.json'
    proto.save(out)
    print(f'wrote {out}')

    if args.config:
        cfg_path = Path(args.config)
        cfg: dict = {}
        if cfg_path.is_file():
            cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
        cfg.setdefault('comment',
                       'Extracted from the corpus\'s own build by the '
                       'onboard-corpus skill.  Regenerate with that skill; '
                       'do not hand-edit.')
        cfg['protocol'] = str(out.relative_to(REPO)) if out.is_relative_to(
            REPO) else str(out)
        cfg_path.write_text(json.dumps(cfg, indent=2) + '\n', encoding='utf-8')
        print(f'merged into {cfg_path}')

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
