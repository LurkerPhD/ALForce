"""The `build` and `prepare` sections have ONE shape, filled from the tree.

Two sections a compile database cannot carry, and both are filled by the
extractor so that a corpus does not hand-keep them a second time.  Three
properties are pinned here, each of which was a way this could be wrong while
still looking well-formed:

* the SHAPE is fixed at the protocol boundary -- the same corpus could
  otherwise spell its optimization map two ways and a consumer would have to
  branch on which;
* the DIRECTORIES are OBSERVED from the recorded commands, not declared, so
  the value cannot drift from the build it describes;
* a prepare op that is not idempotent (no `check`) or cannot be run (no
  `run`) is REFUSED rather than executed on every build.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts_v2.onboard.extract import capture_build, capture_prepare
from scripts_v2.private_protocol import CompileEntry, Protocol, normalise_build


def _entry(stem: str, command: str) -> CompileEntry:
    return CompileEntry.from_json(
        {'directory': '${TREE}/build', 'command': command,
         'file': '${TREE}/SRC/x.f', 'output': 'x.o', 'stem': stem,
         'variant': 'fortran'})


def test_the_shape_is_the_same_however_a_producer_spells_it():
    """`flags.optimize` and a top-level `optimize` are one fact, one shape."""
    nested = normalise_build({'flags': {'optimize': {'-O2': '-O3'},
                                        'policy': ['-falign-functions=64']}})
    flat = normalise_build({'optimize': {'-O2': '-O3'},
                            'flags': {'policy': ['-falign-functions=64']}})
    assert nested == flat, (nested, flat)
    assert nested['flags']['optimize'] == {'-O2': '-O3'}
    assert nested['flags']['policy'] == ['-falign-functions=64']
    assert set(nested) == {'flags', 'module_dirs', 'include_dirs'}


def test_an_empty_build_is_still_the_whole_shape():
    """Absent must not be told from empty: an unused field is empty."""
    b = normalise_build(None)
    assert b == {'flags': {'optimize': {}, 'policy': []},
                 'module_dirs': [], 'include_dirs': []}


def test_the_directories_are_observed_from_the_recorded_commands(tmp_path):
    """`-I`/`-J` on the commands are the authority; both spellings count.

    A declaration kept beside the build could disagree with it, and the
    disagreement is silent -- the modules are found where the command says,
    not where a config says.
    """
    tree = tmp_path / 'tree'
    (tree / 'sub' / 'mod').mkdir(parents=True)
    proto = Protocol(compilation=[
        # `-J dir` and `-Jdir` are one fact told two ways.
        _entry('a', f'gfortran -J{tree}/sub/mod -I {tree}/sub/inc -c x.f'),
        _entry('b', f'gfortran -J {tree}/sub/mod -I{tree}/sub/inc -c y.f'),
    ])
    b = capture_build(proto, tree)
    assert b['module_dirs'] == ['${TREE}/sub/mod'], b
    assert b['include_dirs'] == ['${TREE}/sub/inc'], b


def test_a_declared_policy_flag_travels_because_nothing_observes_it():
    """`-falign-functions=64` is on no command, so it must come from config."""
    proto = Protocol(compilation=[_entry('a', 'gfortran -c x.f')])
    b = capture_build(proto, '/nowhere',
                      cfg={'policy_flags': ['-falign-functions=64'],
                           'optimize': {'-O2': '-O3'}})
    assert b['flags']['policy'] == ['-falign-functions=64']
    assert b['flags']['optimize'] == {'-O2': '-O3'}


def test_submodule_ops_are_derived_from_the_projects_own_gitmodules(tmp_path):
    """".gitmodules" IS the declaration; the fetch command comes with it."""
    root = tmp_path / 'proj'
    root.mkdir()
    (root / '.gitmodules').write_text(
        '[submodule "vendor"]\n\tpath = submodules/vendor\n'
        '[submodule "other"]\n\tpath = submodules/other\n')
    ops = capture_prepare(root)
    assert [o['check']['path'] for o in ops] == ['submodules/vendor',
                                                 'submodules/other']
    assert all(o['op'] == 'submodule' and o['run'].startswith('git submodule')
               for o in ops)


def test_a_declared_prepare_op_keeps_its_place_before_the_derived_ones(tmp_path):
    """A patch that must land before a fetch is not sorted away."""
    root = tmp_path / 'proj'
    root.mkdir()
    (root / '.gitmodules').write_text(
        '[submodule "vendor"]\n\tpath = submodules/vendor\n')
    patch = {'op': 'patch', 'check': {'path': 'marker'},
             'run': 'patch -p1 < fix.patch'}
    ops = capture_prepare(root, declared=[patch])
    assert ops[0] == patch and ops[-1]['op'] == 'submodule'


def test_a_prepare_op_that_is_not_idempotent_is_refused():
    """No `check` means it runs on every build; no `run` means it can never
    satisfy its own check.  Both are `problems()`, not warnings."""
    bad = Protocol(compilation=[_entry('a', 'gfortran -c x.f')],
                   prepare=[{'op': 'patch', 'run': 'patch -p1'}])
    assert any('check' in w for w in bad.problems())
    worse = Protocol(compilation=[_entry('a', 'gfortran -c x.f')],
                     prepare=[{'op': 'patch', 'check': {'path': 'm'}}])
    assert any('run' in w for w in worse.problems())
    ok = Protocol(compilation=[_entry('a', 'gfortran -c x.f')],
                  prepare=[{'op': 'patch', 'check': {'path': 'm'},
                            'run': 'patch -p1'}])
    assert ok.problems() == []


def test_a_protocol_written_without_build_still_round_trips_the_shape():
    """A file from before the section existed must load to the full shape."""
    d = Protocol(compilation=[_entry('a', 'gfortran -c x.f')]).to_json()
    d.pop('build')
    again = Protocol.from_json(json.loads(json.dumps(d)))
    assert set(again.to_json()['build']) == {'flags', 'module_dirs',
                                             'include_dirs'}
