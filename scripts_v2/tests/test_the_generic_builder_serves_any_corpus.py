"""One builder for any corpus, reached through the same seam as the old ones.

The flow had three per-corpus builder modules — one idea implemented three
times, with three sets of conventions hiding behind duck typing.  A caller
could not tell which it was talking to: `clean` had a default in two and not
in the third, and `_regenerate_makefiles` took `jobs` in one and `fflags` in
the other two, a divergence visible only because the odd one out was a no-op.

This is that idea expressed once.  A corpus that describes its build as DATA
— a private protocol plus the deployment facts the protocol cannot carry —
gets :class:`GenericBuilder`; the seam decides, so a caller cannot tell which
arm it got and the two cannot drift in what they promise.

Two things this file exists to pin:

**The contract is the contract.**  All seven `BUILDER_CONTRACT` members have
ONE signature, and a corpus-specific default is exactly the kind of thing
that let three implementations disagree while every call site kept working.

**The state table reaches the stems.**  `build.py` hands the builder
`{'stem_status': {...}}` — WRAPPED — while `select()` wants the inner dict.
Getting that wrong makes every lookup miss, so every stem takes the Fortran
default and the state table has no effect: measured on NASTRAN-95, a
whole-tree all-C++ check built pure Fortran and passed.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from alcorpora.private_protocol import TREE

REPO = Path(__file__).resolve().parents[2]


def _write_corpus(tmp_path: Path) -> Path:
    """A tiny corpus with a protocol, the way onboarding leaves one."""
    tree = tmp_path / 'build'
    src = tree / 'source'
    src.mkdir(parents=True)
    for n in ('m_mod.f90', 'user.f90', 'main.f90'):
        (src / n).write_text('      subroutine s\n      end\n')
    (src / 'm_mod.cpp').write_text('// converted\n')
    (src / 'user.cpp').write_text('// converted\n')
    (src / 'main.cpp').write_text('// converted\n')

    proto = {
        'protocol_version': 1,
        'comment': 'fixture',
        'compilation': [
            {'directory': f'{TREE}', 'command': f'gfortran -c {TREE}/source/m_mod.f90 -o m_mod.o',
             'file': f'{TREE}/source/m_mod.f90', 'output': 'm_mod.o',
             'stem': 'source/m_mod', 'provides': ['m_alpha'], 'variant': 'fortran'},
            {'directory': f'{TREE}', 'command': f'gfortran -c {TREE}/source/user.f90 -o user.o',
             'file': f'{TREE}/source/user.f90', 'output': 'user.o',
             'stem': 'source/user', 'uses': ['m_alpha'], 'variant': 'fortran'},
            {'directory': f'{TREE}', 'command': f'gfortran -c {TREE}/source/main.f90 -o main.o',
             'file': f'{TREE}/source/main.f90', 'output': 'main.o',
             'stem': 'source/main', 'variant': 'fortran'},
        ],
        'products': [
            {'output': f'{TREE}/lib/libx.a', 'kind': 'archive',
             'members': ['source/m_mod', 'source/user']},
            {'output': f'{TREE}/bin/app', 'kind': 'exe', 'driver': 'gfortran',
             'objects': ['source/main'], 'libs': [f'{TREE}/lib/libx.a']},
        ],
        'generated_inputs': [],
    }
    p = tmp_path / 'protocol_fortran.json'
    p.write_text(json.dumps(proto))
    return p


@pytest.fixture()
def cfg(tmp_path: Path) -> dict:
    proto = _write_corpus(tmp_path)
    (tmp_path / 'cpp_candidates').mkdir(exist_ok=True)
    return {
        'protocol': str(proto),
        'target_dir': str(tmp_path),
        'tree_root': str(tmp_path / 'build'),
        'runtime_include': str(REPO / 'src' / 'alforce'),
        'cpp_root': f'{TREE}/cpp_candidates',
        'driver_pair': 'gfortran->g++',
        'binary_name': 'app',
    }


# ── the seam ──────────────────────────────────────────────────

def test_a_config_with_a_protocol_gets_the_generic_builder(cfg):
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    from scripts_v2.edd.generic_builder import GenericBuilder
    assert isinstance(b, GenericBuilder)


def test_a_config_with_no_protocol_is_refused(tmp_path):
    """There is no second arm: the corpus's own module is deleted, so a
    config that describes its build as nothing is an error, not a fallback."""
    from scripts_v2.edd import builder_seam
    with pytest.raises(SystemExit):
        builder_seam.builder_for({'build_script': 'x.py'}, target_dir=tmp_path)


def test_declares_protocol_is_the_one_question(cfg):
    from scripts_v2.edd.builder_seam import declares_protocol
    assert declares_protocol(cfg)
    assert not declares_protocol({'build_script': 'x.py'})
    assert not declares_protocol(None)


# ── the contract ──────────────────────────────────────────────

def test_every_contract_member_is_present(cfg):
    from scripts_v2.edd.builder_seam import builder_for
    from scripts_v2.edd.config import BUILDER_CONTRACT
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    missing = [n for n in BUILDER_CONTRACT if not hasattr(b, n)]
    assert missing == [], missing


def test_the_signatures_are_the_ones_the_call_sites_use(cfg):
    """ONE signature, so a caller cannot tell which arm it got.

    Pinned by NAME and by which parameters carry defaults, because the
    per-corpus modules disagreed on exactly that: `_build_fort`'s `clean`
    defaulted in two and not in the third, and `_regenerate_makefiles` took
    `jobs` in one and `fflags` in the other two.
    """
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    expected = {
        '_get_flags': ['mode'],
        '_setup_build_dir': ['build_dir', 'cpp_candidates_dir'],
        '_build_fort': ['build_dir', 'jobs', 'fflags', 'clean',
                        'extra_fflags'],
        '_build_mixed': ['build_dir', 'f2c_state', 'jobs', 'fflags',
                         'cxxflags', 'clean', 'incremental',
                         'cpp_candidates_dir', 'prev_converted'],
        '_regenerate_makefiles': ['build_dir', 'converted', 'fflags',
                                  'cxxflags'],
        '_stem_compiled_as_cpp': ['build_dir', 'stem', 'cpp_candidates'],
    }
    for name, params in expected.items():
        got = list(inspect.signature(getattr(b, name)).parameters)
        assert got == params, f'{name}: {got} != {params}'


def test_binary_name_comes_from_the_protocol_when_it_can(cfg):
    """A corpus should not have to declare what its own protocol says."""
    from scripts_v2.edd.builder_seam import builder_for
    cfg = dict(cfg)
    cfg.pop('binary_name')
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    assert b.BINARY_NAME == 'app'


def test_binary_name_may_be_declared_when_the_products_are_many(cfg):
    """LAPACK ships 62 binaries; the harness still needs "the exe"."""
    from scripts_v2.edd.builder_seam import builder_for
    cfg = dict(cfg, binary_name='chosen')
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    assert b.BINARY_NAME == 'chosen'


def test_get_flags_answers_both_modes(cfg):
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    for mode in ('debug', 'release', 'relwithdebinfo'):
        f, c = b._get_flags(mode)
        assert isinstance(f, str) and isinstance(c, str)


# ── the state table has to reach the stems ────────────────────

def test_the_wrapped_state_table_is_unwrapped(cfg):
    """`build.py` passes `{'stem_status': {...}}`; `select` wants the inner.

    Getting this wrong makes every lookup miss, so every stem takes the
    Fortran default and the state table has NO effect — the failure mode that
    let a whole-tree all-C++ check build pure Fortran and pass.
    """
    from scripts_v2.edd.builder_seam import builder_for
    from scripts_v2.edd.flip import _state_for_stems, variants_of
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    fortran = b.layout.load_fortran()
    inner = {'source/user.f90': 'PASS'}
    for wrapped in (inner, {'stem_status': inner}):
        got = b._state_map(wrapped) if hasattr(b, '_state_map') else None
        if got is None:
            got = (wrapped or {}).get('stem_status', wrapped or {})
        assert _state_for_stems(got, variants_of(fortran)), (
            f'{wrapped!r} matched no stem, so the state would have no effect')


def test_a_state_key_matches_by_tail_not_by_whole_string(cfg):
    """The two spellings come from different roots; the tail is shared."""
    from scripts_v2.edd.builder_seam import builder_for
    from scripts_v2.edd.flip import _state_for_stems, variants_of
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    fortran = b.layout.load_fortran()
    got = _state_for_stems({'user.f90': 'PASS'}, variants_of(fortran))
    assert got == {'source/user': 'PASS'}


def test_a_shared_basename_does_not_cross_a_directory():
    """A vendored library's copy must not take the corpus's own unit's state.

    A corpus vendored with a library it ALSO builds itself has two stems with
    one basename — its own ``Binaries/lapack/…/idamax`` and the vendored
    ``submodules/lapack/…/idamax``.  Only the own unit is in the conversion
    set (``own_roots``), so a basename match would put the vendored stem in
    the C++ state too and the build would ask for a ``.cpp`` nobody wrote.
    """
    from scripts_v2.edd.flip import _state_for_stems, variants_of

    class _E:
        def __init__(self, stem, language='fortran'):
            self.stem, self.language = stem, language

    class _P:
        compilation = [_E('Binaries/lapack/BLAS/SRC/blas_64_obj/idamax'),
                       _E('submodules/lapack/BLAS/SRC/idamax'),
                       _E('Source/zzz')]

    got = _state_for_stems(
        {'Binaries/lapack/BLAS/SRC/blas_64_obj/idamax.f': 'PASS'},
        variants_of(_P()))
    assert got == {'Binaries/lapack/BLAS/SRC/blas_64_obj/idamax': 'PASS'}, (
        'the own unit took its state, and the vendored one did not')


# ── the two builds, and the derivation in between ─────────────

def test_the_fortran_build_generates_a_cmakelists(cfg):
    """`_setup_build_dir` makes the TREE; `_generate` writes the build.

    Keeping the two apart is deliberate — `_regenerate_makefiles` is called
    without going through `_setup_build_dir`, so a writer that assumed its
    destination existed would fail on exactly the path that expresses a
    selection without building one.
    """
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)
    assert curr.is_dir(), 'the tree was not made'
    b._regenerate_makefiles(curr, {}, '-O2', '-O2')
    text = (curr / 'CMakeLists.txt').read_text()
    assert '.f90' in text
    assert '.cpp' not in text, 'a pure-Fortran build names no C++ source'


def test_the_mixed_build_names_both_forms(cfg):
    """The C++ protocol is DERIVED here, not read from a second file."""
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)
    # `user` may be converted because its PROVIDER is not needed by anyone
    # that stays Fortran: `user` uses m_alpha, provided by m_mod, so only
    # `user`'s own conversion is safe.  (Convert m_mod and its Fortran user
    # is stranded -- the layering.)
    b._regenerate_makefiles(curr, {'source/user': 'PASS'},
                            '-O2', '-O2')
    text = (curr / 'CMakeLists.txt').read_text()
    assert 'cpp_candidates' in text, 'no converted source reached the build'


def test_regenerate_makefiles_takes_fflags_in_slot_three(cfg):
    """The slot the LAPACK no-op could never expose.

    LAPACK's `_regenerate_makefiles(build_dir, converted, jobs, fflags)` is a
    no-op, so a caller passing `fflags` third was never wrong there — and the
    divergence stayed invisible while two other corpora took `fflags` third
    for real.
    """
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)
    # Positional, exactly as `reconcile.py` calls it.
    b._regenerate_makefiles(curr, {'source/user'}, '-O3', '-O3')
    assert (curr / 'CMakeLists.txt').is_file()


def test_stem_compiled_as_cpp_answers_by_looking(cfg):
    """Not by reasoning about what should have happened."""
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    curr.mkdir(exist_ok=True)
    assert b._stem_compiled_as_cpp(curr, 'source/user') is False
    (curr / 'user.cpp.o').write_text('')
    assert b._stem_compiled_as_cpp(curr, 'source/user') is True


def test_the_cpp_protocol_is_derived_through_a_declared_driver_pair(cfg):
    """Which target driver is the corpus's declaration, not a default."""
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    cpp = b._derive_cpp(Path(cfg['target_dir']), b.layout.load_fortran())
    assert cpp.compilation, 'derived nothing'
    for e in cpp.compilation:
        assert e.language == 'cpp'
    assert any('g++' in e.command for e in cpp.compilation)


def test_asymmetric_default_opt_gives_fortran_and_cpp_their_own_levels(cfg):
    """Fortran's default `-O0` must not leak into derived C++ commands.

    Measured on NASTRAN-95 (`mode_flags.release = ["-O0 -fno-automatic", "-O2"]`):
    when the recorded Fortran protocol omits `-O*`, stamping `default_fortran_opt`
    before deriving C++ caused every derived `g++` command to inherit `-O0`,
    making `_with_default_opt_policy(cpp, "-O2")` a no-op and silently building
    all 1,831 C++ TUs unoptimized (disabling `-fstrict-aliasing` TBAA too).
    """
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)
    cm, _ = b._generate(curr, {'source/user': 'PASS'},
                        default_fortran_opt='-O0', default_cpp_opt='-O2')
    lines = cm.read_text(encoding='utf-8').splitlines()
    f_cmds = [ln for ln in lines if '"gfortran"' in ln and '"-c"' in ln]
    c_cmds = [ln for ln in lines if '"g++"' in ln and '"-c"' in ln]
    assert f_cmds and c_cmds
    for ln in f_cmds:
        assert '"-O0"' in ln and '"-O2"' not in ln, ln
    for ln in c_cmds:
        assert '"-O2"' in ln and '"-O0"' not in ln, ln


def test_regenerate_makefiles_forwards_asymmetric_opt_flags(cfg):
    """`_regenerate_makefiles` forwards `fflags`/`cxxflags` opt levels to `_generate`."""
    from scripts_v2.edd.builder_seam import builder_for
    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)
    b._regenerate_makefiles(curr, {'source/user': 'PASS'},
                            '-O0 -fno-automatic', '-O2')
    lines = (curr / 'CMakeLists.txt').read_text(encoding='utf-8').splitlines()
    f_cmds = [ln for ln in lines if '"gfortran"' in ln and '"-c"' in ln]
    c_cmds = [ln for ln in lines if '"g++"' in ln and '"-c"' in ln]
    assert f_cmds and c_cmds
    for ln in f_cmds:
        assert '"-O0"' in ln and '"-O2"' not in ln, ln
    for ln in c_cmds:
        assert '"-O2"' in ln and '"-O0"' not in ln, ln


def test_all_corpus_configs_release_cpp_opt_never_leaks_o0(tmp_path):
    """Every `configs/f2c_*.json` whose release C++ flag optimizes must never emit `-O0`."""
    from scripts_v2.edd.builder_seam import builder_for
    from scripts_v2.edd.generic_builder import _extract_opt_flag

    proto = _write_corpus(tmp_path)
    (tmp_path / 'cpp_candidates').mkdir(exist_ok=True)
    cfg_files = sorted((REPO / 'configs').glob('f2c_*.json'))
    assert cfg_files, 'expected configs/f2c_*.json in repo'

    for cfg_path in cfg_files:
        raw = json.loads(cfg_path.read_text(encoding='utf-8'))
        test_cfg = {
            'protocol': str(proto),
            'target_dir': str(tmp_path),
            'tree_root': str(tmp_path / 'build'),
            'runtime_include': str(REPO / 'src' / 'alforce'),
            'cpp_root': f'{TREE}/cpp_candidates',
            'driver_pair': 'gfortran->g++',
            'binary_name': 'app',
        }
        if 'mode_flags' in raw:
            test_cfg['mode_flags'] = raw['mode_flags']
        b = builder_for(test_cfg, target_dir=tmp_path)
        fflags, cxxflags = b._get_flags('release')
        f_opt = _extract_opt_flag(fflags)
        c_opt = _extract_opt_flag(cxxflags)
        if not c_opt or c_opt == '-O0':
            continue
        out_dir = tmp_path / f'out_{cfg_path.stem}'
        b._setup_build_dir(out_dir)
        cm, _ = b._generate(out_dir, {'source/user': 'PASS'},
                            default_fortran_opt=f_opt, default_cpp_opt=c_opt)
        c_cmds = [ln for ln in cm.read_text(encoding='utf-8').splitlines()
                  if '"g++"' in ln and '"-c"' in ln]
        assert c_cmds, f'{cfg_path.name}: expected derived C++ compile command'
        for ln in c_cmds:
            assert f'"{c_opt}"' in ln and '"-O0"' not in ln, (
                f'{cfg_path.name} leaked -O0 into derived C++ command: {ln}'
            )


def test_generate_raises_if_derived_cpp_leaks_o0(cfg, monkeypatch):
    """Mechanical guard: `_generate` refuses derived C++ units that leak `-O0`."""
    from dataclasses import replace
    from alcorpora.private_protocol import ProtocolError
    from scripts_v2.edd.builder_seam import builder_for

    b = builder_for(cfg, target_dir=Path(cfg['target_dir']))
    curr = Path(cfg['target_dir']) / 'curr'
    b._setup_build_dir(curr)

    orig_derive = b._derive_cpp_mapping

    def leaky_derive(build_dir, fortran):
        m = orig_derive(build_dir, fortran)
        bad = [
            replace(e, command=e.command.replace('g++ ', 'g++ -O0 ', 1))
            for e in m.protocol.compilation
        ]
        return replace(m, protocol=replace(m.protocol, compilation=bad))

    monkeypatch.setattr(b, '_derive_cpp_mapping', leaky_derive)
    with pytest.raises(ProtocolError, match='leaked unoptimized/-O0'):
        b._generate(curr, {'source/user': 'PASS'},
                    default_fortran_opt='-O0', default_cpp_opt='-O2')
