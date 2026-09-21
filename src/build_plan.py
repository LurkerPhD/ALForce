"""Turn a corpus config into the resolved plan the rest of the run consumes.

A corpus describes itself in ``f2c_<name>.json``.  That file is the *front
end*: it names the corpus's private protocol and its tree, and nothing else
about the sources.  Everything after this module works from the answer, not
from the config — the JSON is read once, here, and nothing downstream needs
it again.

There is ONE way a corpus describes itself: its **protocol**, the
compile-database superset the build is generated from.  Reading the units
from the same artifact the build is generated from is what keeps the
converter and the builder from disagreeing; the two channels this replaced
both did, silently — a bare ``compile_commands.json`` names what was
compiled and nothing more, and a ``source_dirs`` scan answers "what is in
the directory", which is not "what the build compiles".
"""

from __future__ import annotations

from typing import Any

from pathlib import Path

from src.compile_commands import FileCompileFlags, parse_compile_commands
from src.output_layout import final_dirs, roots_from_compile_commands
from src.private_protocol import TREE, Protocol

#: Extensions that are a translation unit's source, by language — the same
#: set the protocol's own variants are split on (``onboard.extract``).  A
#: generated unit's ``depends`` also names the rule that ran it and the
#: headers it read, and those are not what decides whose unit it is.
_SOURCE_EXTS = frozenset({
    '.f', '.f77', '.for', '.f90', '.f95', '.f03', '.f08',
    '.F', '.F77', '.FOR', '.F90', '.F95', '.F03', '.F08',
    '.c', '.cc', '.cpp', '.cxx', '.C', '.CPP',
})

#: The instances the flow keeps under one corpus root.  `origin_<mode>` is
#: the corpus's own build — the baseline everything is compared against —
#: and `curr` is the mixed state a flip produced.  Both are TREES in the
#: protocol's sense: `${TREE}` denotes whichever one a given build is for.
ORIGIN_PREFIX = 'origin_'
CURR_NAME = 'curr'


def instance_tree(tree_root: str | Path, instance: str,
                  mode: str = 'release') -> Path:
    """The tree a named instance of *tree_root* lives in.

    *tree_root* is the corpus's BASE root — the directory the flow owns —
    and the instances are the trees under it that a protocol's `${TREE}` can
    denote.  Splitting them this way is what lets one protocol serve both:
    the placeholder means "the tree this build is for", so a baseline build
    binds it to ``origin_<mode>`` and a flip binds it to ``curr``, with no
    edit to the protocol in between.

    A name that is not one of the two is REFUSED rather than joined onto the
    root: a typo would otherwise create a tree nothing reads, and the
    protocol would be resolved against an empty directory instead of failing.
    """
    base = Path(tree_root)
    if instance == CURR_NAME:
        return base / CURR_NAME
    if instance == 'origin' or instance.startswith(ORIGIN_PREFIX):
        name = instance if instance.startswith(ORIGIN_PREFIX) \
            else f'{ORIGIN_PREFIX}{mode}'
        return base / name
    # A name the flow does not mint is still honoured when the tree is
    # THERE.  The guard against a typo exists because a wrong name would
    # create an empty tree nobody reads; a name that names a real tree is
    # a declaration, and a corpus whose build writes its own instance name
    # (`_origin_release_tmp`) can say so.
    if (base / instance).is_dir():
        return base / instance
    raise ValueError(
        f'unknown instance {instance!r}; under {base} the flow keeps '
        f'{CURR_NAME!r} and {ORIGIN_PREFIX}<mode>, and there is no '
        f'{instance!r} tree to use instead')


def capture_tree(cfg: dict) -> Path | None:
    """The tree the corpus's protocol was captured from, if it says.

    ``origin_instance`` is a path RELATIVE TO :func:`instance_tree`'s base —
    where the onboarded protocol's ``${TREE}`` resolves — and it is not one
    of the flow's two instance names: until a corpus's build script writes
    to the canonical ``origin_<mode>``, it writes to a scratch of its own
    (``_origin_release_tmp``, and for MYSTRAN ``_origin_release_tmp/_build``,
    because its build tree is one level down).  Recorded rather than derived,
    because the derivation is silent when wrong.

    Refused if it escapes the base: a value that walks out of the corpus root
    would point the protocol at a tree this corpus does not own, and the
    mistake would surface as thousands of files that do not exist.
    """
    root = cfg.get('tree_root') or cfg.get('build_tree')
    inst = cfg.get('origin_instance')
    if not root or not inst:
        return None
    base, sub = Path(root), Path(inst)
    if sub.is_absolute() or '..' in sub.parts:
        raise ValueError(
            f'origin_instance {inst!r} must be a path UNDER tree_root '
            f'({base}); an absolute one or one with `..` points the protocol '
            f'at a tree this corpus does not own')
    return base / sub


def protocol_tree(cfg: dict) -> Path | None:
    """What ``${TREE}`` means for the protocol *cfg* names, or ``None``.

    The one place a caller asks this, so the answer cannot differ between
    the reader of the protocol and the generator of a build from it.
    """
    return capture_tree(cfg) or (Path(cfg['tree_root'])
                                 if cfg.get('tree_root') else None)


def corpus_source_root(cfg: dict) -> Path | None:
    """Where the corpus's OWN sources live, as a path to test candidates against.

    A corpus is vendored TOGETHER WITH the third-party libraries it links —
    MYSTRAN ships ``submodules/{lapack,BLAS,superlu,metis,GKlib}`` beside its
    own ``Source/``.  Those are not the corpus.  What must not happen is
    CONVERTING them: conversion rewrites a unit into C++ and its Fortran form
    stops being built, which turns a library the corpus links into thousands
    of units of the corpus's own translation burden.  Measured on MYSTRAN, the
    conversion set had gone from the corpus's 1964 own units to all 3106, and
    LAPACK's ``dp`` (``la_constants.f90``) collided by name with MYSTRAN's own
    ``dp`` (``LSQ_MYSTRAN.f90``), which is what broke TEST 4.

    The root is the config's own ``corpus_root``, mapped into the protocol's
    tree through the corpus's ``overlay`` — the same mapping that puts the
    sources where the build looks for them.  A corpus that declares no
    ``corpus_root`` gets ``None`` and keeps its whole protocol: this is a
    NARROWING a corpus asks for, never a default applied behind its back.
    """
    own = cfg.get('corpus_root')
    tree = protocol_tree(cfg)
    if not own or tree is None:
        return None
    key = str(own).strip('/')
    for src, dst in (cfg.get('overlay') or []):
        src = str(src).strip('/')
        if key != src and not key.startswith(src + '/'):
            continue
        tail = key[len(src):].lstrip('/')
        return (Path(tree) / str(dst).strip('/') / tail).resolve()
    # No overlay moves it: the checkout path IS where the build reads it, so
    # the root is relative to the directory the config was read from.
    base = Path(cfg.get('_config_dir') or '.')
    return (base / key).resolve()


def _under(path: Any, root: Path) -> bool:
    """Is *path* *root* itself or below it?  Resolved, so spellings agree."""
    p = Path(path)
    try:
        p = p.resolve()
    except OSError:
        return False
    return p == root or root in p.parents


def own_sources(cfg: dict, sources: list[Any],
                generated: list[dict] | None = None) -> list[Any]:
    """*sources* narrowed to the corpus's own units.

    Membership is decided by the unit's DEPENDENCY CHAIN, not by where its
    file happens to sit.  That distinction is not academic — a corpus whose
    build GENERATES sources has units that are its own code living outside
    its own tree:

    * LAPACK's 3489 ``*_64.f`` units are made from its OWN ``BLAS/SRC``,
      ``SRC`` and ``TESTING`` sources by ``GenerateSuffixedSource.cmake``.
      They are LAPACK's code, built into ``liblapack.a`` and the 31 ``_64``
      test executables, and converting them is the corpus's own regression
      test — the vendored-MYSTRAN case just below shows what they look like
      when they belong to someone else.
    * MYSTRAN's 570 generated units are made from ``src_overlay/submodules/
      lapack`` — a VENDORED library that MYSTRAN's own CMake compiles with
      ``enable_language(Fortran)`` into ``Binaries/lapack/lib/liblapack.a``
      and links.  Nothing in MYSTRAN's tree declares their inputs; they are
      the library's.

    A path test cannot tell those apart — both are ``*_64.f`` files in a
    build directory — and measured, a ``corpus_root`` PREFIX keeps ZERO of
    MYSTRAN's 3106 and wrongly drops all 3489 of LAPACK's own.  The protocol
    already records what decides it: a generated unit's ``depends`` names the
    source it was made from, so a unit is the corpus's iff its input is.

    Two limits, both because the answer must be exact rather than optimistic:
    a generated unit whose inputs are NOT all known (a rule with no recorded
    inputs, or one depending on something outside the corpus) is kept, so the
    narrowing never drops a unit it cannot justify dropping; and an empty
    result is REFUSED rather than returned, because that means the corpus
    root describes a different tree from the protocol and every unit would
    silently stop being converted.
    """
    root = corpus_source_root(cfg)
    if root is None:
        return sources
    tree = protocol_tree(cfg)

    def _abs(p: Any) -> Path:
        text = str(p).replace(TREE, str(tree)) if tree is not None else str(p)
        return Path(text)

    # Membership is transitive, so it is computed to a fixed point: a unit is
    # the corpus's iff every source it was generated from is.  A generated
    # unit feeding another generator (LAPACK's ``INSTALL/*_64`` preprocessing
    # helpers do) would otherwise be decided before the unit it depends on.
    #
    # The status of a source that is NOT itself a compiled unit is not
    # decided here: it is whatever its own inputs say, in Fortran or C, and a
    # source nobody claims is not the corpus's.  That last clause is what
    # keeps a vendored library's generated units out — their inputs exist,
    # are compiled, and are located under the VENDOR's tree, not the
    # corpus's, so the chain declines to claim them however deep it goes.
    status: dict[str, bool] = {
        str(Path(s).resolve()): _under(s, root) for s in sources}
    order = list(generated or ())
    for _ in range(len(order) + 1):
        changed = False
        for g in order:
            key = str(_abs(g.get('output', '')).resolve())
            if status.get(key):
                continue
            inputs = [str(_abs(d).resolve())
                      for d in (g.get('depends') or ())
                      if Path(str(d)).suffix in _SOURCE_EXTS]
            if not inputs:
                continue          # a rule with no recorded source: keep it
            if all(status.get(i) is True for i in inputs):
                status[key] = True
                changed = True
        if not changed:
            break

    kept = [s for s in sources if status.get(str(Path(s).resolve()), False)]
    if not kept:
        raise ValueError(
            f'the corpus root {root} (from corpus_root={cfg.get("corpus_root")!r}'
            f' and overlay={cfg.get("overlay")!r}) holds none of the '
            f'{len(sources)} units the protocol names; the two describe '
            f'different trees, so nothing would be converted')
    return kept


def resolve(cfg: dict, project_dir: Path | None = None) -> dict:
    """Add the resolved plan to *cfg* and return it.

    Added keys (all absolute, all the consumer needs):

    ``sources``        files to convert
    ``tree_roots``     the tree(s) those files live in
    ``source_to_dir``  each source's output directory, relative to its own
                       tree root (the rule is :mod:`src.output_layout`'s)
    ``file_flags``     per-file compiler flags, keyed by absolute path
    ``cc_roots``       the tree roots the compile database itself names

    The config's own keys are left in place — this is a front-end input, and
    a caller that re-resolves must get the same answer rather than falling
    down the no-database path.  Nothing *downstream* of the front end should
    read them; the plan is what travels.
    """
    if project_dir is not None:
        cfg['_config_dir'] = Path(project_dir).resolve()

    # ONE channel: the corpus's private protocol.  A protocol IS a
    # compile-database superset and it is what the build is generated from,
    # so the units that get converted and the units that get built come from
    # the same list — which is the whole point.  Two other channels used to
    # feed this and both are gone:
    #
    #   * ``compile_commands`` — a bare database a project's own build
    #     exports.  It says what was compiled and nothing about products,
    #     modules or generated sources, so the build could not be produced
    #     from it; and LAPACK's entries named a different member set than the
    #     protocol's units, so converter and builder disagreed about the
    #     corpus.
    #   * ``source_dirs`` — a directory scan.  It answers "what is IN the
    #     directory", which is not "what the build compiles".  The difference
    #     is not academic: NASTRAN-95 scans 1846 files and builds 1830, and
    #     the extras are units no target references.
    #
    # A corpus that declares no protocol is a hard error rather than a
    # fallback: falling back is what let the two disagree silently.
    proto_path = cfg.get('protocol')
    if not proto_path:
        raise ValueError(
            "corpus declares no 'protocol'; every corpus is described by its "
            "private protocol now (see .github/skills/onboard-corpus)")
    # ...and neither is a declared protocol that is not there.  The file is an
    # INPUT the onboard skill wrote beside the corpus, so its absence has one
    # cause worth naming — and a bare FileNotFoundError from the reader names
    # the path without saying what was supposed to be at it.
    proto_file = Path(proto_path)
    if not proto_file.is_file():
        raise ValueError(
            f"the protocol {proto_file} is not there; it is captured from a "
            f"reference build and committed beside the corpus "
            f"(see .github/skills/onboard-corpus), so a missing one means "
            f"this corpus has not been onboarded in this checkout")
    # What `${TREE}` means.  The protocol cannot carry it without pinning
    # itself to one machine, so the corpus declares it — and a protocol read
    # WITHOUT it resolves every placeholder as a relative path and names files
    # that do not exist (measured, LAPACK: 3489 of them).
    tree_root = protocol_tree(cfg)
    cmds = parse_compile_commands(proto_file, tree_root=tree_root)
    sources = sorted({c.file for c in cmds})
    # The corpus's OWN units, not every unit its build compiles.  A corpus is
    # vendored with the third-party libraries it links, and those are built
    # into archives rather than converted; see :func:`own_sources`.  The
    # protocol stays whole — it is the build's faithful description — and the
    # BUILD still builds all of it; only the conversion set narrows.  The
    # generated inputs are read from the same file, because a generated unit's
    # ``depends`` is what decides whose code it actually is.
    generated = Protocol.load(proto_file).generated_inputs
    sources = own_sources(cfg, sources, generated)
    roots = roots_from_compile_commands(proto_path, tree_root=tree_root)
    cfg['cc_roots'] = list(roots)

    # The per-file facts come from the SAME object every other consumer
    # reads, assembled once here from the database and the config's own
    # loose flags -- instead of a `{path: flags}` dict built beside it, which
    # is how the plan and the pipeline could describe one source two ways.
    from src.compile_facts import build_compile_facts, facts_from_pipeline_args
    # The corpus's own two spellings, merged.  `pipeline_args` is a real
    # channel (convert_project appends it to the run_pipeline command), so a
    # fact stated only there must be read from there -- reading a
    # nonexistent `cfg['fno_automatic']` instead recorded False for two
    # corpora that plainly say `--fno-automatic`.
    stated = facts_from_pipeline_args(cfg.get('pipeline_args') or [])
    cfg['compile_facts'] = build_compile_facts(
        sources,
        cc_path=proto_path,
        tree_root=tree_root,
        fc=stated.get('fc') or cfg.get('fc'),
        int_width=stated.get('int_width'),
        real_width=stated.get('real_width'),
        fno_automatic=stated.get('fno_automatic'),
        finit_local_zero=stated.get('finit_local_zero'),
        include_dirs=tuple(cfg.get('include_dirs') or ()),
    )
    file_flags = {str(Path(s).resolve()):
                  cfg['compile_facts'].for_file(s) for s in sources}

    cfg['sources'] = sources
    cfg['tree_roots'] = list(roots)
    cfg['source_to_dir'] = final_dirs(sources, roots)
    cfg['file_flags'] = file_flags
    # `fc` is the DATABASE's answer when there is one: every entry records the
    # compiler it ran, so a corpus described by its build does not restate it,
    # and must not silently get a default.  (`gfortran` happens to be right
    # for LAPACK only because LAPACK IS gfortran; an ifort corpus would have
    # been converted as gfortran.)  This is the one place the database is
    # parsed, so it is the one place the answer can come from.  A corpus that
    # DOES declare `fc` is not second-guessed.
    if 'fc' not in cfg and cmds:
        cfg['fc'] = cmds[0].flags.compiler
    cfg.setdefault('fc', 'gfortran')
    cfg.setdefault('pipeline_args', [])
    cfg.setdefault('module_dirs', [])
    cfg.setdefault('include_dirs', [])
    return cfg


def from_plan(cfg: dict) -> tuple[list[Path], dict[Path, str]]:
    """The resolved ``(sources, source_to_dir)`` from an already-resolved plan.

    Downstream code calls this instead of re-scanning the tree or re-parsing
    the compile database.  A missing plan is a loud error, not a silent
    fallback: a consumer that can rebuild the answer from the raw config is
    a consumer that will eventually disagree with the front end about it,
    and the disagreement shows up far away as a file placed where nobody
    looks.  Resolving is the front end's job — see :func:`resolve`.
    """
    missing = [k for k in ('sources', 'source_to_dir') if k not in cfg]
    if missing:
        raise ValueError(
            f"config was not resolved (missing {', '.join(missing)}); call "
            f"src.build_plan.resolve(cfg) at load time — code past the "
            f"front end reads the plan, never the raw config")
    return list(cfg['sources']), dict(cfg['source_to_dir'])


def flags_for(plan: dict, source: Any) -> FileCompileFlags:
    """The resolved flags for *source*, or the corpus-wide defaults."""
    entry = plan.get('file_flags', {}).get(str(source))
    return entry if isinstance(entry, FileCompileFlags) else FileCompileFlags()
