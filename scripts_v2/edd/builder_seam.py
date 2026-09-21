"""The seam: hand a config's build duties to the right builder.

`EddContext` used to reach straight for the corpus's own Python module.  It
now asks this module for a builder, which answers one of two ways:

* the config declares a **private protocol** — the generic builder, which
  knows nothing about the corpus beyond the data it was onboarded with;
* the config declares only a ``build_script`` — the corpus's own module, as
  before.

Both arms are live during the migration and the second is the transition
path: it disappears when the last corpus is onboarded and its builder module
is deleted.  One function decides, so a caller cannot tell which arm it got
and the two cannot drift in what they promise.
"""

from __future__ import annotations

from pathlib import Path

from . import config as cfg_mod

__all__ = ['builder_for', 'declares_protocol', 'layout_from_config']


def declares_protocol(cfg: dict | None) -> bool:
    """Does this config describe its build as DATA?

    A protocol declaration is the new form.  Its presence is what separates
    "onboarded" from "still carrying a Python builder", and it is asked here
    rather than at each call site so the answer is one answer.
    """
    return bool((cfg or {}).get('protocol'))


def layout_from_config(cfg: dict, *, target_dir: Path,
                       args=None) -> 'object':
    """Build a :class:`CorpusLayout` from a corpus config.

    Everything the generic builder needs that the protocol cannot carry is
    read off the config here, in ONE place: the two roots, the driver pair,
    the runtime include, the declared policy flags.  A corpus that declares
    none of them still works, because the defaults are the values the three
    corpora actually use — but each default is a statement about them, so a
    corpus that differs says so.
    """
    from .generic_builder import CorpusLayout, DEFAULT_MODE_FLAGS

    protocol = cfg['protocol']
    if isinstance(protocol, str):
        protocol = {'fortran': protocol}
    runtime_include = cfg.get('runtime_include') or str(
        Path(__file__).resolve().parents[2] / 'src')

    mode_flags = dict(DEFAULT_MODE_FLAGS)
    # A config may declare `(fflags, cxxflags)` per mode; a corpus that
    # declares one pair applies it to the modes the loops use.
    declared = cfg.get('mode_flags')
    if declared:
        mode_flags.update({k: tuple(v) for k, v in declared.items()})
    elif cfg.get('flags'):
        mode_flags['release'] = tuple(cfg['flags'])
        mode_flags['relwithdebinfo'] = tuple(cfg['flags'])

    return CorpusLayout(
        target_dir=Path(target_dir),
        # Relative paths in a corpus config resolve from the config's own
        # directory, which is the convention every other key in that file
        # follows (`compile_commands` is spelled `build_lapack/...`).
        config_dir=Path(cfg.get('_config_dir') or cfg.get('_repo_root')
                        or Path(__file__).resolve().parents[2]),
        protocol_fortran=protocol.get('fortran', 'protocol_fortran.json'),
        # The C++ protocol is DERIVED, not read.  This key exists only as an
        # escape hatch for a corpus that has a hand-written one; a flow that
        # reads it instead of deriving made the C++ side empty, and `select`
        # then had no C++ entry to choose — every stem built as Fortran
        # whatever the state table said.
        protocol_cpp=protocol.get('cpp'),
        cpp_root=cfg.get('cpp_root', '${TREE}/cpp_candidates'),
        runtime_include=runtime_include,
        corpus_root=cfg.get('corpus_root', ''),
        driver_pair=cfg.get('driver_pair', 'gfortran->g++'),
        mode_flags=mode_flags,
        extra_includes=tuple(cfg.get('extra_includes', ())),
        policy_flags=tuple(cfg.get('policy_flags', ())),
        object_rule=cfg.get('object_rule', 'source_name'),
        fc=cfg.get('fc', 'gfortran'),
        binary_name=cfg.get('binary_name', ''),
        extra_fflags=cfg.get('extra_fflags', ''),
        cmake_generator=cfg.get('cmake_generator', 'Ninja'),
        overlay=tuple(tuple(x) for x in cfg.get('overlay', ())),
    )


def builder_for(cfg: dict, *, target_dir: Path, args=None):
    """The builder this config's build duties go to.

    Protocol first: a config that describes its build as data gets the
    generic implementation.  A config that does not keeps its own module
    until it is onboarded.
    """
    if declares_protocol(cfg):
        from .generic_builder import GenericBuilder
        return GenericBuilder(layout_from_config(cfg, target_dir=target_dir,
                                                 args=args))
    return cfg_mod.import_builder(cfg)
