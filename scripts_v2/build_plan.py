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

from alforce.compile_commands import FileCompileFlags, parse_compile_commands
from alforce.output_layout import final_dirs, roots_from_compile_commands
from alcorpora.private_protocol import TREE, Protocol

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

    Answered ABSOLUTELY — resolved against the config's own directory, the
    way :func:`corpus_root` already resolves ``${CORPUS}``.  Both values
    travel together and every committed config spells the two the same way,
    so a relative one anchors to the config's directory and NOT to whatever
    cwd the reader happened to have.  ``src/compile_commands.py`` anchors a
    still-relative expansion to the PROTOCOL's parent, and the protocol sits
    beside the corpus while the config sits at the repo root — measured, that
    turned ``build_arpackng/origin_release`` into
    ``benchmark/018-arpack-ng/build_arpackng/origin_release``: a path that
    looks plausible and names nothing.
    """
    tree = (capture_tree(cfg) or (Path(cfg['tree_root'])
                                  if cfg.get('tree_root') else None))
    if tree is None:
        return None
    base = cfg.get('_config_dir')
    return (base / tree) if (base and not tree.is_absolute()) else tree


def corpus_root(cfg: dict) -> Path | None:
    """What ``${CORPUS}`` means for the protocol *cfg* names, or ``None``.

    The counterpart of :func:`protocol_tree`, resolved the same way (relative
    to the config's directory) and answered in the same one place.  It is the
    corpus checkout the protocol sits beside: the files the build only READS
    are spelled against it, so the protocol does not pin itself to the
    machine that captured it.  ``None`` when the corpus does not declare one
    — a protocol whose read paths are still absolute needs no anchor.
    """
    declared = cfg.get('corpus_root')
    if not declared:
        return None
    p = Path(declared)
    base = cfg.get('_config_dir')
    return (base / p) if (base and not p.is_absolute()) else p


def roots_from_config(cfg: dict | None) -> list[Path] | None:
    """The tree roots for a corpus config, or ``None``.

    Answered from the corpus's private PROTOCOL alone — it is the authority
    on which trees exist and where they begin, because it was captured from
    the build.  A ``source_dirs`` scan cannot see the build tree at all, so
    it was never a substitute; it used to stand here as a fallback, and the
    fallback is what let the converter and the builder disagree.

    Lives here (not in ``output_layout``) because it is the protocol that
    answers it: ``protocol_tree`` is this module's, and a layer-1 module must
    not reach into layer 2 to borrow it.
    """
    if not cfg:
        return None
    proto = cfg.get('protocol')
    if not proto:
        return None
    return roots_from_compile_commands(proto, tree_root=protocol_tree(cfg),
                                        corpus_root=corpus_root(cfg))


def own_sources(proto: 'Protocol', sources: list[Any], *,
                tree_root: Path | str | None = None,
                corpus: Path | str | None = None) -> list[Any]:
    """*sources* narrowed to the units the PROTOCOL says are the corpus's.

    Membership is the protocol's answer, not the consumer's.  WHICH units are
    the corpus's own is a fact about the project, established where the
    project is read — by the onboarding skill, from the build's own record of
    the sub-projects it pulled in — and recorded in ``own_roots``.  A
    consumer that re-derived it from a config field was computing an answer
    the protocol already held, which is how the same corpus came to be scoped
    two different ways.

    ``own_roots`` empty means the corpus declares no narrowing: every unit is
    its own.  That is the case for a corpus whose build vendors nothing —
    LAPACK and NASTRAN-95 — so an absent declaration keeps the whole
    protocol rather than converting nothing.

    The roots are stated in the protocol's own spelling (``${TREE}`` anchored
    stems), and the units are tested as stems, because that is the identity
    the whole protocol is keyed on: a file path would have to be re-spelled
    to match, which is a second answer that can drift.  A unit that matches
    no root is refused rather than dropped, because a protocol whose roots
    exclude everything is a protocol describing some other tree.

    Any vendored unit whose Fortran ``MODULE`` is transitively ``USE``d by an
    own unit (via ``uses`` -> ``provides``) is included in the closure:
    generated C++ units cannot link against Fortran-compiled F90+ module
    ``.o`` files, whereas F77 external libraries such as MYSTRAN's
    ``submodules/lapack`` have no ``USE`` edges and remain excluded.
    """
    roots = tuple(getattr(proto, 'own_roots', ()) or ())
    if not roots:
        return sources

    from alcorpora.tree_anchor import expand_tree

    def _expand(text: str) -> str:
        return expand_tree(text, tree_root, corpus=corpus) if '$' in text \
            else text

    # The unit's IDENTITY is the protocol's ``stem``, so the test is made in
    # that space.  Deriving a stem from ``file`` does not work and fails
    # QUIETLY in the worst direction: ``file`` is ABSOLUTE (the placeholder
    # appears only in generated outputs and products), so a strip of
    # ``${TREE}`` removes nothing, every unit keeps its whole absolute path,
    # and NOTHING matches a root — measured, that refused all 3106 of
    # MYSTRAN's units with "the roots hold none of them".
    # `e.file` is spelled with a PLACEHOLDER now (`${CORPUS}/...` or
    # `${TREE}/...`) rather than recorded absolute, so it must be EXPANDED
    # before it can be matched against the resolved `sources` -- keying on
    # the raw spelling left every unit unmatched and refused all 3104 of
    # MYSTRAN's with "the roots hold none of them".
    by_file: dict[str, str] = {}
    by_stem: dict[str, Any] = {}
    providers_by_mod: dict[str, list[str]] = {}
    users_by_mod: dict[str, list[str]] = {}
    for e in proto.compilation:
        if e.stem:
            by_stem.setdefault(e.stem, e)
            for mod in getattr(e, 'provides', ()) or ():
                providers_by_mod.setdefault(mod.lower(), []).append(e.stem)
            for mod in getattr(e, 'uses', ()) or ():
                users_by_mod.setdefault(mod.lower(), []).append(e.stem)
        if not e.file or not e.stem:
            continue
        resolved = _expand(e.file)
        for key in (e.file, resolved, str(Path(resolved).resolve())):
            by_file.setdefault(key, e.stem)

    def _stem(path: Any) -> str:
        text = str(path)
        return by_file.get(text) or by_file.get(str(Path(text).resolve()), '')

    closure: set[str] = {
        stem for stem in by_stem
        if any(stem == r or stem.startswith(r + '/') for r in roots)
    }
    worklist = list(closure)
    while worklist:
        cur = worklist.pop()
        entry = by_stem.get(cur)
        if entry is None:
            continue
        for mod in getattr(entry, 'uses', ()) or ():
            for provider in providers_by_mod.get(mod.lower(), ()):
                if provider not in closure:
                    closure.add(provider)
                    worklist.append(provider)
        for mod in getattr(entry, 'provides', ()) or ():
            for user in users_by_mod.get(mod.lower(), ()):
                if user not in closure:
                    closure.add(user)
                    worklist.append(user)

    kept = [s for s in sources if _stem(s) in closure]
    if not kept:
        raise ValueError(
            f"the protocol's own_roots {roots!r} hold none of the "
            f'{len(sources)} units it names; the roots describe a different '
            f'tree from the units, so nothing would be converted')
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
            "private protocol now (see the onboard-project skill in ALCorpora)")
    # ...and neither is a declared protocol that is not there.  The file is an
    # INPUT the onboard skill wrote beside the corpus, so its absence has one
    # cause worth naming — and a bare FileNotFoundError from the reader names
    # the path without saying what was supposed to be at it.
    proto_file = Path(proto_path)
    if not proto_file.is_file():
        # A corpus's protocol is COMMITTED, gzipped, beside the tree it is
        # expanded into: it is the input the whole flow is reproducible from,
        # and the raw form is megabytes of repeated absolute paths that
        # compress to a few per cent.  A fresh checkout therefore has the
        # `.gz` and not the `.json`, and expanding it here keeps every other
        # reader's path exactly as it was.
        #
        # Refusing instead is what happened before, and the refusal named a
        # file the checkout was never going to have — "committed beside the
        # corpus" was true of the intent and not of the layout.
        packed = Path(str(proto_file) + '.gz')
        if packed.is_file():
            proto_file.parent.mkdir(parents=True, exist_ok=True)
            Protocol.load(packed).save(proto_file)
        else:
            raise ValueError(
                f"the protocol {proto_file} is not there, and neither is its "
                f"committed form {packed}; it is captured from a reference "
                f"build by the onboard-project skill, so a missing one means "
                f"this corpus has not been onboarded in this checkout")
    # What `${TREE}` means.  The protocol cannot carry it without pinning
    # itself to one machine, so the corpus declares it — and a protocol read
    # WITHOUT it resolves every placeholder as a relative path and names files
    # that do not exist (measured, LAPACK: 3489 of them).  `${CORPUS}` is the
    # same question for the paths the build only READS, and its value is the
    # corpus checkout the config declares.
    tree_root = protocol_tree(cfg)
    corpus = corpus_root(cfg)
    cmds = parse_compile_commands(proto_file, tree_root=tree_root,
                                  corpus_root=corpus)
    sources = sorted({c.file for c in cmds})
    # The corpus's OWN units, not every unit its build compiles.  A corpus is
    # vendored with the third-party libraries it links, and those are built
    # into archives rather than converted; see :func:`own_sources`.  The
    # protocol stays whole — it is the build's faithful description — and the
    # BUILD still builds all of it; only the conversion set narrows.  The
    # generated inputs are read from the same file, because a generated unit's
    # ``depends`` is what decides whose code it actually is.
    proto = Protocol.load(proto_file)
    sources = own_sources(proto, sources, tree_root=tree_root,
                          corpus=corpus)
    roots = roots_from_compile_commands(proto_path, tree_root=tree_root,
                                        corpus_root=corpus)
    cfg['cc_roots'] = list(roots)

    # The per-file facts come from the SAME object every other consumer
    # reads, assembled once here from the database and the config's own
    # loose flags -- instead of a `{path: flags}` dict built beside it, which
    # is how the plan and the pipeline could describe one source two ways.
    from scripts_v2.compile_facts import build_compile_facts, facts_from_pipeline_args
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
        corpus_root=corpus_root(cfg),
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
            f"scripts_v2.build_plan.resolve(cfg) at load time — code past the "
            f"front end reads the plan, never the raw config")
    return list(cfg['sources']), dict(cfg['source_to_dir'])


def flags_for(plan: dict, source: Any) -> FileCompileFlags:
    """The resolved flags for *source*, or the corpus-wide defaults."""
    entry = plan.get('file_flags', {}).get(str(source))
    return entry if isinstance(entry, FileCompileFlags) else FileCompileFlags()
