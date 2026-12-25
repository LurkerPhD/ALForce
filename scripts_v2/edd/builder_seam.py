"""The seam: hand a config's build duties to the right builder.

`EddContext` used to reach straight for the corpus's own Python module.  It
now asks this module for a builder, which answers ONE way: the config
declares a **private protocol** and gets the generic builder, which knows
nothing about the corpus beyond the data it was onboarded with.

That is not a choice any more.  There used to be a second arm — a config
that declared only a ``build_script`` kept the corpus's own module — and it
was the transition path: it disappears when the last corpus is onboarded and
its builder module is deleted.  All three corpora are onboarded and their
modules are deleted, so the arm is gone.  A config with no ``protocol`` is
REFUSED here, loudly, rather than falling back to a module that cannot exist.
"""

from __future__ import annotations

import re
from pathlib import Path

from alcorpora.private_protocol import Protocol, expand_tree

from alcorpora.verify import log
from alcorpora.verify.log import Action

__all__ = ['builder_for', 'declares_protocol', 'layout_from_config',
           'openmp_sources']


def declares_protocol(cfg: dict | None) -> bool:
    """Does this config describe its build as DATA?

    A protocol declaration is the only form now.  It is asked here rather
    than at each call site so the answer is one answer.
    """
    return bool((cfg or {}).get('protocol'))


_MOD_DEF_RE = re.compile(
    r'^\s*module\s+(?!procedure\b|subroutine\b|function\b)([a-zA-Z]\w*)',
    re.IGNORECASE,
)
_OMP_COND_USE_RE = re.compile(
    r'^(?:\s*!\$|[cC*]\$)\s+use\s+(?:,\s*(?:non_intrinsic|intrinsic)\s*::\s*|::\s*)?([a-zA-Z]\w*)',
    re.IGNORECASE,
)
_OPENMP_STD_MODULES = frozenset({
    'omp_lib', 'omp_lib_kinds',
    'iso_fortran_env', 'iso_c_binding',
    'ieee_arithmetic', 'ieee_exceptions', 'ieee_features',
})


def openmp_sources(cfg: dict) -> list[str]:
    """The COMPILED sources of this corpus that carry an OpenMP sentinel.

    The user's rule is "once an OpenMP statement is recognised in the source
    code, give the whole corpus the OpenMP flags".  This answers the first
    half of it, as a fact about the corpus rather than a judgement: a unit is
    listed iff the build COMPILES it and its text contains a directive
    introduced by one of the OpenMP sentinels (F2018 6.2).

    **The scope is the compile list, never the corpus tree.**  A corpus
    ships sources it does not build — MYSTRAN carries
    ``submodules/superlu/FORTRAN/test_omp.F``, which contains four OpenMP
    directives and appears in NO compile entry.  A tree-wide search finds it,
    turns OpenMP on, and the corpus's flags change for a file the build never
    reads.  Measured on the shipped corpora (hits that ARE compiled):
    013-MYSTRAN 4, 014-lapack 10, 017-toml-f 1, 020-test-drive 1, and
    012 / 015 / 016 / 018 none — so a tree-wide scan would silently change
    at least 013's flags through a file its build never compiles.

    An unreadable or absent source is simply not a hit — a file the build
    lists but that cannot be read cannot be shown to need the flag, and the
    protocol resolves its paths against the tree the build reads.
    """
    from scripts_v2.build_plan import protocol_tree, corpus_root
    from alforce.lexer.lexer import is_omp_directive

    declared = cfg.get('protocol')
    if not declared:
        return []
    if isinstance(declared, str):
        declared = {'fortran': declared}
    path = Path(declared.get('fortran') or '')
    if not path.is_absolute():
        base = Path(cfg.get('_config_dir') or cfg.get('_repo_root')
                    or Path(__file__).resolve().parents[2])
        path = base / path
    if not path.is_file():
        return []

    tree = protocol_tree(cfg)
    corpus = corpus_root(cfg)
    proto = Protocol.load(path)
    hits: list[str] = []
    has_protocol_openmp = False
    defined_mods: set[str] = set(_OPENMP_STD_MODULES)
    cond_uses: set[str] = set()
    for entry in proto.compilation:
        cmd = entry.command_line()
        if '-fopenmp' in cmd or '-qopenmp' in cmd:
            has_protocol_openmp = True
        for provided in getattr(entry, 'provides', ()) or ():
            defined_mods.add(str(provided).lower())
        spelled = entry.file
        if not spelled:
            continue
        try:
            resolved = (expand_tree(spelled, str(tree),
                                    corpus=str(corpus) if corpus else None)
                        if '$' in spelled else spelled)
        except (KeyError, ValueError):
            continue
        try:
            text = Path(resolved).read_text(errors='replace')
        except OSError:
            continue
        if _states_an_unconditional_sentinel(text, is_omp_directive):
            hits.append(spelled)
        for line in text.splitlines():
            m = _MOD_DEF_RE.match(line)
            if m:
                defined_mods.add(m.group(1).lower())
            u = _OMP_COND_USE_RE.match(line)
            if u:
                cond_uses.add(u.group(1).lower())
    if hits and not has_protocol_openmp:
        missing = sorted(mod for mod in cond_uses if mod not in defined_mods)
        if missing:
            log.action(
                'skipping synthesized OpenMP flags: conditional OpenMP USE '
                f"references module(s) absent from protocol: {', '.join(missing[:5])}",
                action=Action.INFO,
            )
            return []
    return sorted(hits)


def _states_an_unconditional_sentinel(text: str, is_omp_directive) -> bool:
    """Does *text* state an OpenMP requirement, or only offer one?

    The rule above is about a directive the source STATES: outside an
    OpenMP build a sentinel is a comment, so a corpus that means it must be
    built with the flags.  A directive the source puts behind
    ``#if defined(_OPENMP)`` is a different statement — the source itself
    says "when OpenMP is on", and the corpus's own compile commands are
    what answer that question.  Counting it as a requirement overrides the
    author's choice twice over.

    Measured on the LAPACK corpus, which is why this distinction exists:
    all ten of its sentinel-bearing sources guard them this way and NONE of
    its 6794 recorded compile commands carries an OpenMP switch.  Turning
    the flag on therefore ran the product in a parallel mode the reference
    never had — ``iparam2stage`` read ``omp_get_num_threads()`` as 24 where
    the reference read 1 — and the resulting ``ssg`` driver deadlocked in
    libgomp's barrier (11.7 s for 2000 trivial parallel regions, 0.05 s
    with the spin-wait off) until ctest's 60 s budget expired.  The
    reference stayed serial because ITS compiler is the one left without
    ``-fopenmp``, so its own ``#if`` deleted the block.

    A sentinel OUTSIDE any ``_OPENMP`` conditional still counts, and so
    does one inside an ``#ifdef _OPENMP`` branch of a file that also has an
    unguarded directive: the guard governs only its own region.
    """
    depth_openmp = 0   # conditional nesting depth inside an _OPENMP region
    cond_depth = 0     # total conditional nesting depth
    for line in text.splitlines():
        head = line.lstrip()
        if head.startswith('#'):
            lowered = re.sub(r'\s+', '', head[1:]).lower()
            if lowered.startswith(('if', 'ifdef', 'ifndef')):
                cond_depth += 1
                if '_openmp' in lowered:
                    depth_openmp = cond_depth
            elif lowered.startswith(('endif', 'else', 'elif')):
                if depth_openmp and cond_depth == depth_openmp:
                    depth_openmp = 0
                if lowered.startswith('endif'):
                    cond_depth = max(0, cond_depth - 1)
            continue
        if depth_openmp:
            continue
        if is_omp_directive(line):
            return True
    return False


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
    # `runtime_include` may be declared relative to the config (the repo root)
    # when this is reached without going through `config.load_config`.  Resolve
    # it against the config dir so a generated build's `-I` is absolute.
    _cfg_dir = Path(cfg.get('_config_dir') or cfg.get('_repo_root')
                    or Path(__file__).resolve().parents[2])
    _ri = cfg.get('runtime_include') or 'src/alforce'
    if not Path(_ri).is_absolute():
        _ri = str(_cfg_dir / _ri)
    runtime_include = _ri
    # Likewise `tree_root`: `protocol_tree` reads it, and a relative value
    # would resolve every `${TREE}` against the cwd.
    if cfg.get('tree_root') and not Path(cfg['tree_root']).is_absolute():
        cfg = {**cfg, 'tree_root': str(_cfg_dir / cfg['tree_root'])}

    # Where the protocol's own `${TREE}` and `${CORPUS}` resolve.  Read
    # through the same functions the front end uses (`src/build_plan`), so
    # the tree the mapping places a source in is the tree the converter wrote
    # it in — two derivations of this would be two answers, which is exactly
    # the defect this closes.
    #
    # `${CORPUS}` is the one that used to be left out: it was passed through
    # as the config SPELLED it, so a relative value (`benchmark/014-lapack`)
    # reached `flat_cmake` and was written into the generated build's
    # dependency paths, where it resolves against the BUILD directory and
    # names a file that is not there.  Measured on LAPACK: the build asked
    # for `.../curr/cpp_candidates/benchmark/014-lapack/lapack/TESTING/EIG/
    # test_wq_rwork.cpp`.  `build_plan.corpus_root` resolves against the
    # config's own directory, so it has to see the same one this function
    # does.
    from scripts_v2.build_plan import protocol_tree, corpus_root as _corpus_root
    cfg = {**cfg, '_config_dir': str(_cfg_dir)}
    capture = protocol_tree(cfg)
    corpus = _corpus_root(cfg)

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
        corpus_root=str(corpus) if corpus else '',
        capture_tree=capture,
        driver_pair=cfg.get('driver_pair', 'gfortran->g++'),
        mode_flags=mode_flags,
        extra_includes=tuple(cfg.get('extra_includes', ())),
        policy_flags=tuple(cfg.get('policy_flags', ())),
        # Source optimization levels that must NOT carry to the converted
        # C++, mapped to the level the corpus is built at instead
        # (``{"-O2": "-O3"}``).  Corpus-level, because only the corpus whose
        # converted level is actually wrong should move: a pair-level rule
        # would rewrite it for every corpus sharing the pair.
        optimize=dict(cfg.get('optimize', {}) or {}),
        object_rule=cfg.get('object_rule', 'source_name'),
        fc=cfg.get('fc', 'gfortran'),
        binary_name=cfg.get('binary_name', ''),
        extra_fflags=cfg.get('extra_fflags', ''),
        cmake_generator=cfg.get('cmake_generator', 'Ninja'),
        overlay=tuple(tuple(x) for x in cfg.get('overlay', ())),
        # A SOURCE fact decides this, not a config key: there is no
        # `openmp` to declare, because whether the corpus needs the flags is
        # answered by what its build compiles (see `openmp_sources`).
        openmp=bool(openmp_sources(cfg)),
    )


def builder_for(cfg: dict, *, target_dir: Path, args=None):
    """The builder this config's build duties go to.

    A corpus that does not describe its build as data cannot be built.  The
    refusal is a hard error rather than a fallback: the fallback was the
    corpus's own Python module, and those are deleted, so a quiet fallback
    would only produce a confusing failure later.
    """
    if not declares_protocol(cfg):
        log.action("config declares no 'protocol' — every corpus is described "
                   "by its private protocol now (see the onboard-project "
                   "skill in ALCorpora, the PDD layer)", action=Action.ERROR)
        raise SystemExit(1)
    from .generic_builder import GenericBuilder
    return GenericBuilder(layout_from_config(cfg, target_dir=target_dir,
                                             args=args))
