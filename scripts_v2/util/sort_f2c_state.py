#!/usr/bin/env python3
"""Sort f2c_state.json stem_status by status priority.

Usage:
    python3 scripts/util/sort_f2c_state.py <f2c_state.json>
    python3 scripts/util/sort_f2c_state.py build_nastran/f2c_state.json -o sorted.json

Priority (top to bottom):
  BUILD_FAIL → CRASHED → DIFF → TIMEOUT → SLOW → TODO → PASS
"""

import json
import sys
from pathlib import Path

STATUS_ORDER = {
    'BUILD_FAIL': 0,
    'CRASHED':    1,
    'DIFF':       2,
    'TIMEOUT':    3,
    'SLOW':       4,
    'TODO':       5,
    'PASS':       6,
}


def sort_key(item):
    """Sort by status priority, then alphabetically by stem name."""
    _key, status = item
    return (STATUS_ORDER.get(status, 99), _key)


def main():
    if len(sys.argv) < 2:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(1)

    src = Path(sys.argv[1])
    out = None
    if '-o' in sys.argv:
        i = sys.argv.index('-o')
        if i + 1 < len(sys.argv):
            out = Path(sys.argv[i + 1])

    data = json.loads(src.read_text())
    if 'stem_status' not in data:
        print(f"ERROR: {src} has no 'stem_status' key", file=sys.stderr)
        sys.exit(1)

    sorted_items = sorted(data['stem_status'].items(), key=sort_key)
    data['stem_status'] = dict(sorted_items)

    dst = out if out else src
    dst.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n')
    print(f"Sorted {len(sorted_items)} stems → {dst}")


if __name__ == '__main__':
    main()
