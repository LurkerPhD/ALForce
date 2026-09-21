"""Turn a corpus config into the resolved plan the rest of the run consumes.

A corpus describes itself in ``f2c_<name>.json``.  That file is the *front
end*: it says where the sources are, which compiler, which flags, and
optionally where a ``compile_commands.json`` records what the real build
does.  Everything after this module works from the answer, not from the
config — the JSON is read once, here, and nothing downstream needs it again.

The two ways a corpus can describe itself must produce **one** answer:

* a corpus that exports ``compile_commands.json`` is described by its real
  build — the files that actually get compiled, each one's own flags, and the
  two trees a build can span (the source tree and the build tree, the latter
  holding such generated sources as LAPACK's ``_64`` mirrors);
* a corpus that does not is described by its ``source_dirs`` — the files are
  what a scan finds, the flags are the corpus-wide ones, and there is a
  single tree.

Both paths fill the same fields, so a consumer never asks which one it got.
That is the point: a hand-written declaration and a real build database
disagree silently, and the disagreement surfaces far away as a file placed
where nobody looks.
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

import os
from pathlib import Path

from src.compile_commands import FileCompileFlags, parse_compile_commands
from src.output_layout import final_dirs, roots_from_compile_commands

# Both upper- and lower-case extensions: `Path.glob` is case-sensitive on
# POSIX, and MYSTRAN ships .F90/.F03 sources (e.g. L1A-BD/BD_PARAM.F90).
# Dropping them made the dependency index miss their MODULE/USE edges —
# a producer (USE_IFs/BD_PARAM_USE_IFs) then had no consumer recorded,
# landed in the wrong layer, and was converted to C++ while its Fortran
# consumer still needed the .mod (false bad apple / false clean).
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


FORTRAN_PATS = ('*.f', '*.F', '*.f90', '*.F90', '*.f95', '*.F95',
                '*.f03', '*.F03', '*.f08', '*.F08', '*.for', '*.FOR',
                '*.f77', '*.F77')


def scan_sources(source_dirs: Any) -> list[Path]:
    """Every Fortran source below *source_dirs*, sorted by path."""
    sources: list[Path] = []
    for d in source_dirs:
        dp = Path(d)
        if not dp.is_dir():
            continue
        for pat in FORTRAN_PATS:
            sources.extend(sorted(dp.glob(pat)))
    return sources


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

    # `protocol` is deliberately NOT read here yet.  A protocol IS a
    # compile-database superset, so reading it as one is meant to work — but
    # a corpus that declares `source_dirs` is described by THOSE (see the
    # module docstring), and its protocol names what the BUILD compiled,
    # which for MYSTRAN is the overlay copy the build made rather than the
    # corpus's own sources.  Folding the two together moved MYSTRAN's units
    # from `benchmarks/MYSTRAN/Source/**` to
    # `build_mystran/_origin_release_tmp/src_overlay/**`, which shifts every
    # state-table key by one component and re-roots where converted sources
    # land.  That migration is a real change with a real consequence and it
    # is not this module's to make silently; until it is made deliberately,
    # a build-described corpus is one that declares `compile_commands`.
    cc = cfg.get('compile_commands')
    # What `${TREE}` means, when the database is a private protocol.  The
    # protocol cannot carry it without pinning itself to one machine, so the
    # corpus declares it — and a protocol read WITHOUT it resolves every
    # placeholder as a relative path and names 3489 files that do not exist
    # (measured, LAPACK).  `tree_root` is the config's, under those two
    # names, because one is the protocol's vocabulary and one is the build's.
    tree_root = protocol_tree(cfg)
    if cc:
        cmds = parse_compile_commands(Path(cc), tree_root=tree_root)
        sources = sorted({c.file for c in cmds})
        roots = roots_from_compile_commands(cc, tree_root=tree_root)
        cfg['cc_roots'] = list(roots)
    else:
        cmds = []
        sources = scan_sources(cfg.get('source_dirs', []))
        roots = _roots_from_source_dirs(cfg.get('source_dirs', []))
        cfg['cc_roots'] = []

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
        cc_path=cc,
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


def _roots_from_source_dirs(source_dirs: Any) -> list[Path]:
    """The single tree a corpus without a compile database declares.

    Its root is the common parent of the declared dirs — the same value
    ``compile_commands`` would have implied for the corpus side, so the two
    paths agree on layout even though only one of them knows about a build
    tree.
    """
    dirs = [Path(d).resolve() for d in source_dirs]
    if not dirs:
        return []
    return [Path(os.path.commonpath([str(d) for d in dirs]))]


def flags_for(plan: dict, source: Any) -> FileCompileFlags:
    """The resolved flags for *source*, or the corpus-wide defaults."""
    entry = plan.get('file_flags', {}).get(str(source))
    return entry if isinstance(entry, FileCompileFlags) else FileCompileFlags()
