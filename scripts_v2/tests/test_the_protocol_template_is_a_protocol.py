"""The protocol template IS a protocol, and it is the shape every corpus fills.

The skill's whole job is to FILL THIS TEMPLATE IN, so the template is the
contract: a section the template omits is a section the skill cannot be told
to produce, and a shape the mechanism refuses is a shape the skill would have
to unlearn.  Three properties, each pinned below, and one more the whole task
rests on: the compilation half must read as a standard compile database, so a
cc-only consumer works (the protocol is a cc SUPERSET, not a replacement).

The template's example must also be SELF-CONSISTENT — a product whose members
no compilation entry defines is refused by `problems()`, and a template whose
own example is refused teaches the wrong shape.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts_v2.private_protocol import Protocol

_REPO = Path(__file__).resolve().parents[2]
_TEMPLATE = (_REPO / '.github' / 'skills' / 'onboard-corpus' / 'reference'
             / 'protocol-template.json')

#: Every top-level section the shape has.  The template must declare all of
#: them, so a corpus is never left guessing whether a section it does not use
#: should be absent or empty.
_SECTIONS = ('protocol_version', 'capture', 'compilation', 'generated_inputs',
             'products', 'build', 'prepare', 'own_roots', 'tests',
             'support_files', 'comment')


def _template() -> dict:
    return json.loads(_TEMPLATE.read_text())


def _without_prose(node):
    """The template with every ``_``-prefixed key removed, recursively."""
    if isinstance(node, dict):
        return {k: _without_prose(v) for k, v in node.items()
                if not k.startswith('_')}
    if isinstance(node, list):
        return [_without_prose(x) for x in node]
    return node


def test_the_template_is_a_protocol_the_mechanism_ACCEPTS():
    """Stripping the annotations must leave a protocol `problems()` passes.

    A template whose own example is refused — here, a product naming a stem no
    compilation entry defines — teaches the skill a shape it will have to
    unlearn, and the failure would surface inside a build far from the cause.
    """
    proto = Protocol.from_json(_without_prose(_template()))

    assert proto.problems() == []


def test_the_template_declares_EVERY_section():
    """A template missing a section cannot teach that section.

    Measured: a corpus that generates nothing simply omitted
    `generated_inputs`, so a consumer could not tell "this corpus has none"
    from "this reader did not look".  Every section must be present, empty
    ones as `[]`.
    """
    tmpl = _template()
    missing = [s for s in _SECTIONS if s not in tmpl]
    assert not missing, f'the template omits: {missing}'


def test_the_template_NAMES_no_corpus():
    """It is the shape of a protocol, not any corpus's protocol."""
    import re
    text = json.dumps(_template())
    found = re.findall(r'\b(nastran|mystran|lapack)\b', text, re.I)
    assert not found, (
        f'the template names a corpus ({sorted(set(found))}); it must '
        'describe the SHAPE, with placeholders')


def test_the_compilation_half_reads_as_a_standard_compile_database(tmp_path):
    """The protocol is a cc SUPERSET: a cc-only consumer must be able to read
    `compilation` and ignore everything else.

    That is the whole reason the first four fields are the compile-database
    fields unchanged, and it is load-bearing at the layer boundary — layer 1
    is handed the protocol AS its compile database.
    """
    from src.compile_commands import parse_compile_commands

    tree = tmp_path / 'tree'
    (tree / 'build').mkdir(parents=True)
    plain = _without_prose(_template())
    text = json.dumps(plain).replace('${TREE}', str(tree))
    cc = tmp_path / 'cc.json'
    cc.write_text(text)

    cmds = parse_compile_commands(cc, tree_root=tree)

    stems = {Path(c.file).stem for c in cmds}
    assert 'isamax' in stems and 'sasum' in stems, stems
    # The four standard fields survived as standard fields.
    for c in cmds:
        assert c.directory and c.file and c.flags is not None
