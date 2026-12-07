"""ALForce hands layer 1 the protocol AS its compile database.

The protocol IS the transpiler's compile database (see AGENTS.md: layer 1 is
given it directly, with no conversion step).  A protocol is a JSON OBJECT
whose ``compile_commands`` element is the standard array, with extras on each
entry — and layer 1's reader must take that object, keep the standard four
fields as standard fields, and ignore the extras.  That boundary is what
ALForce owns; the shape of any given template is PDD's.
"""

from __future__ import annotations

import json
from pathlib import Path


def test_a_protocol_reads_as_a_standard_compile_database(tmp_path):
    """Layer 1 takes a protocol OBJECT, not just a bare cc array.

    The four standard fields must survive as standard fields — this is the
    whole reason they are the compile-database fields unchanged — and the
    superset keys (``stem``, ``language``, …) must be ignored rather than
    choke the reader.
    """
    from alforce.compile_commands import parse_compile_commands

    tree = tmp_path / 'tree'
    (tree / 'build').mkdir(parents=True)
    proto = {
        'protocol_version': 1,
        'compile_commands': [
            {'directory': '${TREE}/build',
             'command': 'gfortran -O2 -c ${TREE}/BLAS/SRC/isamax.f',
             'file': '${TREE}/BLAS/SRC/isamax.f', 'output': 'isamax.f.o',
             'stem': 'BLAS/SRC/isamax', 'language': 'fortran'},
            {'directory': '${TREE}/build',
             'command': 'gfortran -O2 -c ${TREE}/BLAS/SRC/sasum.f',
             'file': '${TREE}/BLAS/SRC/sasum.f', 'output': 'sasum.f.o',
             'stem': 'BLAS/SRC/sasum', 'language': 'fortran'},
        ],
    }
    cc = tmp_path / 'protocol.json'
    cc.write_text(json.dumps(proto).replace('${TREE}', str(tree)))

    cmds = parse_compile_commands(cc, tree_root=tree)

    stems = {Path(c.file).stem for c in cmds}
    assert stems == {'isamax', 'sasum'}, stems
    for c in cmds:
        assert c.directory and c.file and c.flags is not None
