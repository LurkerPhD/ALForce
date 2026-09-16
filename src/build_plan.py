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
FORTRAN_PATS = ('*.f', '*.F', '*.f90', '*.F90', '*.f95', '*.F95',
                '*.f03', '*.F03', '*.f08', '*.F08', '*.for', '*.FOR',
                '*.f77', '*.F77')


def scan_sources(source_dirs) -> list[Path]:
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

    cc = cfg.get('compile_commands')
    cmds = []
    if cc:
        cmds = parse_compile_commands(Path(cc))
        sources = sorted({c.file for c in cmds})
        file_flags = {str(c.file): c.flags for c in cmds}
        roots = roots_from_compile_commands(cc)
        cfg['cc_roots'] = list(roots)
    else:
        sources = scan_sources(cfg.get('source_dirs', []))
        file_flags = {}
        roots = _roots_from_source_dirs(cfg.get('source_dirs', []))
        cfg['cc_roots'] = []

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


def _roots_from_source_dirs(source_dirs) -> list[Path]:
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


def flags_for(plan: dict, source) -> FileCompileFlags:
    """The resolved flags for *source*, or the corpus-wide defaults."""
    entry = plan.get('file_flags', {}).get(str(source))
    return entry if isinstance(entry, FileCompileFlags) else FileCompileFlags()
