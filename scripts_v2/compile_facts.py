"""The one place a run's compiler facts are assembled.

A conversion is driven by inputs that say the same kinds of things from
different directions:

* ``--compile-commands`` — a real build's record: per-file command, working
  directory, source, object.
* ``--int8`` / ``--real8`` / ``--fno-automatic`` / ``--finit-local-zero`` /
  ``--include-dir`` / ``--fc`` — the caller describing the build by hand.
* a private protocol (a compile-database superset) — the same record plus
  what the flow needs and cc cannot express.

Before this module each one reached a DIFFERENT pipeline step, so the same
fact could be stated twice and disagree, or be stated once and reach half
the pipeline:

    --compile-commands            -> discover      (pipeline.py:167)
    --int8/--real8/...            -> transpile     (pipeline.py:180)
    --include-dir / --fc          -> preprocess    (pipeline.py:169)

The damage that causes is not theoretical: ``-i8`` lived either in the
per-file ``FileCompileFlags`` or in the global ``PassContext.int_width``
with nothing reconciling them, and passes read BOTH — ``flags_for_file()``
is the per-file side, ``common_layout`` / ``module_use_pass`` /
``kind_resolution`` are the global side.  With no compile database the
per-file layer was empty outright, so ``--int8`` reached only the global
passes.

``CompileFacts`` is what all of them fold into, once, at the front end.
Its shape does not depend on which input was supplied, and every consumer
reads it rather than the raw inputs.

The compile database is the natural carrier — it holds a per-file command,
and everything else folds into a default — but the object is in memory and
needs no file.  ``to_compile_commands()`` projects it back out, and a fact
the caller described with flags gets a synthesized command so that the
projection is a real database a cc consumer can read.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional, Sequence, TypeVar

from alforce.compile_commands import FileCompileFlags, parse_compile_commands
from alcorpora.private_protocol import PROTOCOL_VERSION

#: The built-in fallbacks, used when neither the caller nor a database says.
DEFAULT_COMPILER = 'gfortran'
DEFAULT_INT_WIDTH = 4
DEFAULT_REAL_WIDTH = 4

#: The fields a caller can state by hand, and that a database can therefore
#: be contradicted about.  Named so a conflict can say which one it was.
_SCALAR_FLAGS = ('compiler', 'int_width', 'real_width', 'fno_automatic',
                 'finit_local_zero')


@dataclass(frozen=True)
class CompileFact:
    """One translation unit: the standard four fields plus derived flags.

    The four are the compile-database fields, so an entry read from a
    database and an entry synthesized from ``--int8`` are the same kind of
    object.  ``flags`` is *derived* from ``command`` rather than stored
    beside it as a second authority.

    ``synthesized`` marks an entry the caller described with flags instead
    of a build recording it — the distinction matters when reporting where
    a fact came from, and it is why such an entry carries a command built
    from those flags rather than an empty one.
    """

    directory: str
    command: str
    file: str
    output: str
    flags: FileCompileFlags
    synthesized: bool = False

    def to_json(self) -> dict:
        """The standard four fields — the projection a cc consumer reads."""
        return {'directory': self.directory, 'command': self.command,
                'file': self.file, 'output': self.output}

    def to_manifest(self) -> dict:
        return {'directory': self.directory, 'command': self.command,
                'file': self.file, 'output': self.output,
                'synthesized': self.synthesized,
                'flags': self.flags.as_dict()}

    @classmethod
    def from_manifest(cls, d: dict) -> 'CompileFact':
        return cls(directory=d['directory'], command=d['command'],
                   file=d['file'], output=d.get('output', ''),
                   synthesized=bool(d.get('synthesized', False)),
                   flags=FileCompileFlags.from_dict(d['flags']))


def command_for(fc: str, flags: FileCompileFlags, source: Path,
                output: str = '') -> str:
    """The command line a set of facts implies.

    A fact that came from a compile database carries the database's own
    command.  A fact the caller described with flags has none — and an
    entry with no command is not a compile-database entry at all, because
    the standard parser skips it.  The projection would then not round-trip
    and "the database is the carrier" would be hollow.

    The spelling is the vocabulary ``src/compile_commands.py`` already
    reads (``-fdefault-integer-8`` as readily as ``-i8``), so a synthesized
    entry survives the round trip unchanged.
    """
    parts = [fc]
    if flags.int_width == 8:
        parts.append('-fdefault-integer-8')
    if flags.real_width == 8:
        parts.append('-fdefault-real-8')
    if flags.fno_automatic:
        parts.append('-fno-automatic')
    if flags.finit_local_zero:
        parts.append('-finit-local-zero')
    if flags.fixed_format is True:
        parts.append('-ffixed-form')
    elif flags.fixed_format is False:
        parts.append('-ffree-form')
    for d in flags.include_dirs:
        parts += ['-I', d]
    parts += ['-c', str(source), '-o', output or f'{source}.o']
    return ' '.join(shlex.quote(x) for x in parts)


@dataclass
class CompileFacts:
    """The run's compiler facts, assembled once at the front end.

    ``entries`` is keyed by absolute source path and covers **every**
    source the run will convert.  A source no database records still gets
    one, synthesized from the resolved default, so a consumer never has to
    decide what a missing entry means and never falls back on its own.
    """

    entries: dict[str, CompileFact] = field(default_factory=dict)
    default: FileCompileFlags = field(default_factory=FileCompileFlags)
    provenance: str = 'flags'
    conflicts: list[str] = field(default_factory=list)
    #: The one answer the cross-file passes read (COMMON layout, module
    #: use).  Derived from the entries so it cannot drift from them.
    globals: FileCompileFlags = field(default_factory=FileCompileFlags)
    #: Which ``default`` fields a source actually stated.  A field left at
    #: the built-in value because nothing said otherwise must not later be
    #: reported as "the database says X" when it said nothing at all.
    default_set: dict[str, bool] = field(default_factory=dict)
    #: Fields the database RECORDS but whose entries DISAGREE.  That is a
    #: statement in itself ("this is not one value"), not an absence, so a
    #: CLI flag about it is a conflict rather than a fill-in.
    cc_disagreed: set[str] = field(default_factory=set)

    # ── reading ───────────────────────────────────────────────
    def for_file(self, source: Path | str) -> FileCompileFlags:
        """The effective flags for one source, every field filled in."""
        entry = self.entries.get(str(Path(source).resolve()))
        if entry is None:
            return replace(self.default)
        return _overlay(entry.flags, self.default)

    def global_flags(self) -> FileCompileFlags:
        """What the cross-file passes read.

        Those passes have no single file to ask about, so they need one
        answer for the run.  It is derived from the entries rather than
        restated, so it cannot drift from them.
        """
        return replace(self.globals)

    # ── writing ───────────────────────────────────────────────
    def to_compile_commands(self) -> list[dict]:
        """The projection: a standard ``compile_commands.json`` view."""
        return [e.to_json() for e in self._ordered()]

    def to_manifest(self) -> dict:
        """The serialized form the pipeline steps read.

        The steps are separate processes, so the object itself cannot
        travel between them; this is how it crosses.  Within a process the
        object is the authority and this is not consulted.
        """
        return {
            'provenance': self.provenance,
            'default': self.default.as_dict(),
            'globals': self.globals.as_dict(),
            'conflicts': list(self.conflicts),
            'default_set': dict(self.default_set),
            'cc_disagreed': sorted(self.cc_disagreed),
            'entries': [e.to_manifest() for e in self._ordered()],
        }

    @classmethod
    def from_manifest(cls, d: dict) -> 'CompileFacts':
        return cls(
            entries={str(Path(e['file']).resolve()): CompileFact.from_manifest(e)
                     for e in d.get('entries', ())},
            default=FileCompileFlags.from_dict(d.get('default', {})),
            provenance=d.get('provenance', 'flags'),
            conflicts=list(d.get('conflicts', ())),
            globals=FileCompileFlags.from_dict(
                d.get('globals') or d.get('default', {})),
            default_set=dict(d.get('default_set', {})),
            cc_disagreed=set(d.get('cc_disagreed', ())),
        )

    def log_lines(self) -> list[str]:
        """What to tell the operator about where these facts came from."""
        out = [f'compile facts from {self.provenance}: '
               f'{len(self.entries)} translation unit(s)']
        out += [f'  CONFLICT {c}' for c in self.conflicts]
        return out

    def _ordered(self) -> list[CompileFact]:
        return [self.entries[k] for k in sorted(self.entries)]


def _overlay(entry: FileCompileFlags, default: FileCompileFlags) -> FileCompileFlags:
    """*entry*'s fields, with *default* filling the ones it left unset.

    Include paths are **added** rather than replaced: a source with its own
    ``-I`` is still compiled with the corpus-wide ones, so treating the two
    as alternatives would drop the caller's directories for every file that
    happens to name one of its own.

    ``fno_automatic``/``finit_local_zero``/``fixed_format`` are the
    tri-state fields (``None`` means the command did not say), so each is
    filled only when it is ``None`` — a plain truthiness test would let an
    explicit ``-fautomatic`` be overwritten by the corpus-wide
    ``-fno-automatic``.
    """
    merged = list(entry.include_dirs)
    for d in default.include_dirs:
        if d not in merged:
            merged.append(d)
    return FileCompileFlags(
        compiler=entry.compiler or default.compiler,
        int_width=entry.int_width or default.int_width,
        real_width=entry.real_width or default.real_width,
        fno_automatic=(entry.fno_automatic if entry.fno_automatic is not None
                       else default.fno_automatic),
        finit_local_zero=(entry.finit_local_zero
                          if entry.finit_local_zero is not None
                          else default.finit_local_zero),
        fixed_format=(entry.fixed_format if entry.fixed_format is not None
                      else default.fixed_format),
        include_dirs=merged,
    )


_T = TypeVar('_T')


def _consensus(values: Sequence[_T]) -> tuple[Optional[_T], bool]:
    """``(value, agreed)`` — the single value, or ``(None, False)``.

    A global default is only worth deriving when the run agrees with itself.
    LAPACK is why: its database holds 3491 entries at ``-i4`` and 3489 at
    ``-i8`` (measured), so there is no corpus-wide integer width to report,
    and picking the larger population would be a silent lie for 3489 files.
    """
    seen = set(values)
    if len(seen) == 1:
        return next(iter(seen)), True
    return None, False


def facts_from_pipeline_args(argv: Sequence[str]) -> dict:
    """The CLI flags a corpus's ``pipeline_args`` would hand the pipeline.

    A corpus states its build two ways: structured fields, and a list of
    arguments passed straight through to ``run_pipeline.py``.  This reads
    the second into the first, so a caller can build the facts WITHOUT
    inventing a value for something the corpus said in the other spelling.

    It exists because a first cut of the ``build_plan`` wiring read
    ``cfg.get('fno_automatic')`` — a key no corpus config has — and so
    recorded ``fno_automatic=False`` for two corpora whose ``pipeline_args``
    plainly say ``--fno-automatic``.  Facts derived from the wrong source
    are worse than absent: a later consumer cannot tell.
    """
    flags: dict = {}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ('--int8', '-i8'):
            flags['int_width'] = 8
        elif a in ('--real8', '-r8'):
            flags['real_width'] = 8
        elif a == '--fno-automatic':
            flags['fno_automatic'] = True
        elif a == '--finit-local-zero':
            flags['finit_local_zero'] = True
        elif a == '--fc' and i + 1 < len(argv):
            i += 1
            flags['fc'] = argv[i]
        elif a == '--include-dir' and i + 1 < len(argv):
            i += 1
            flags.setdefault('include_dirs', []).append(argv[i])
        i += 1
    return flags


def build_compile_facts(
    sources: Sequence[Path | str],
    *,
    cc_path: Optional[Path | str] = None,
    tree_root: Optional[Path | str] = None,
    corpus_root: Optional[Path | str] = None,
    fc: Optional[str] = None,
    int_width: Optional[int] = None,
    real_width: Optional[int] = None,
    fno_automatic: Optional[bool] = None,
    finit_local_zero: Optional[bool] = None,
    include_dirs: Sequence[str] = (),
) -> CompileFacts:
    """Assemble the run's compiler facts from whatever the caller supplied.

    Every ``Optional`` argument is **three-state**: ``None`` means the
    caller did not say, which is different from saying the built-in value.
    That distinction is what lets the database be the authority — a
    ``store_true`` flag cannot express it, so a database's answer could
    never become the default.

    Priority, most authoritative first:

    1. **the compile database** — a recording of what the build actually
       ran, which the caller's own parameters describe only approximately
    2. what the caller said on the command line, for what (1) does not cover
    3. the built-in default

    Where (1) and (2) disagree the database wins, and the disagreement is
    **recorded** in ``conflicts`` rather than settled silently: a caller
    who passed a contradicting flag wants to hear about it, not to have it
    quietly ignored.
    """
    src_paths: list[Path] = [Path(s) for s in sources]
    facts = (_from_database(cc_path, tree_root, corpus_root)
             if cc_path else _empty())
    cc_default, cc_set = facts.default, facts.default_set

    cli = {'compiler': fc, 'int_width': int_width, 'real_width': real_width,
           'fno_automatic': fno_automatic,
           'finit_local_zero': finit_local_zero}
    built_in = {'compiler': DEFAULT_COMPILER, 'int_width': DEFAULT_INT_WIDTH,
                'real_width': DEFAULT_REAL_WIDTH, 'fno_automatic': False,
                'finit_local_zero': False}

    # A field the database RECORDS but whose entries disagree is not
    # unstated — the database is saying "this is not one value".  Filling it
    # from a CLI flag would spread one setting over a corpus the database
    # says is mixed: LAPACK is exactly this (3305 entries at -i4, 3489 at
    # -i8), so `--int8` would have given its 3305 four-byte files an
    # eight-byte COMMON layout.  The per-file entries stay authoritative and
    # the global stays at the built-in default.
    disagreed = facts.cc_disagreed
    conflicts = list(facts.conflicts)
    resolved: dict[str, Any] = {}
    for name in _SCALAR_FLAGS:
        said = cli[name]
        if cc_set.get(name):
            resolved[name] = getattr(cc_default, name)
            if said is not None and said != resolved[name]:
                conflicts.append(
                    f'{name}: the command line says {said!r}, the compile '
                    f'database says {resolved[name]!r} — the database wins')
        elif name in disagreed and said is not None:
            conflicts.append(
                f'{name}: the command line says {said!r}, but the compile '
                f'database does not agree on a value — each entry keeps its '
                f'own and the global stays at the built-in default')
            resolved[name] = built_in[name]
        elif said is not None:
            resolved[name] = said
        else:
            resolved[name] = built_in[name]

    default = FileCompileFlags(
        compiler=str(resolved['compiler']),
        int_width=int(resolved['int_width']),
        real_width=int(resolved['real_width']),
        fno_automatic=bool(resolved['fno_automatic']),
        finit_local_zero=bool(resolved['finit_local_zero']),
        fixed_format=None,
        include_dirs=list(include_dirs),
    )

    entries: dict[str, CompileFact] = {}
    for s in src_paths:
        key = str(s.resolve())
        recorded = facts.entries.get(key)
        if recorded is not None:
            entries[key] = recorded
            continue
        # No recording of this source, so describe it with the facts that
        # DO hold for the run — and give it a real command, because an
        # entry with an empty one is skipped by every cc parser and the
        # projection would not survive a round trip.
        entries[key] = CompileFact(
            directory=str(s.parent),
            command=command_for(default.compiler, default, s),
            file=key, output=f'{key}.o', flags=default, synthesized=True)

    return CompileFacts(
        entries=entries, default=default,
        provenance='compile-commands' if cc_path else 'flags',
        conflicts=conflicts,
        globals=_derive_globals(entries, default),
        default_set={k: True for k in resolved},
    )


def _empty() -> 'CompileFacts':
    return CompileFacts(provenance='flags')


def _compilation_of(data: object) -> list:
    """The compile entries of *data*, whichever of the two shapes it is.

    A plain ``compile_commands.json`` is a bare array; a protocol is an
    object whose ``compile_commands`` holds the same array.  One reader for
    both, so a protocol cannot read differently from its own projection.
    """
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        comp = data.get('compile_commands')
        if not isinstance(comp, list):
            # ``compilation`` is the pre-rename spelling, still READ.
            comp = data.get('compilation')
        if comp is None:
            raise ValueError(
                "this is a JSON object but has no 'compile_commands' array, "
                "so it is neither a compile_commands.json nor a protocol")
        # A version this code does not read must be REFUSED, not read as a
        # bare array: a newer protocol may mean something else by a field,
        # and silently taking its compilation half would drop every superset
        # field the flow depends on while reporting success.
        ver = data.get('protocol_version')
        if ver != PROTOCOL_VERSION:
            raise ValueError(
                f'protocol_version {ver!r} is not {PROTOCOL_VERSION} — this '
                f'code cannot read that protocol')
        if not isinstance(comp, list):
            raise ValueError("'compile_commands' must be an array")
        return comp
    raise ValueError(f'expected a compile database or a protocol, '
                     f'got {type(data).__name__}')


def _parse_via_format_parser(path: Path, raw: list,
                             tree_root: Optional[Path | str] = None,
                             corpus_root: Optional[Path | str] = None) -> dict:
    """The flag vocabulary, read through the one format parser.

    The entries may have come from a protocol, so the parser is handed the
    COMPILATION ARRAY rather than the file: it is a cc parser, and a
    protocol is an object around that array.  Writing the array out for it
    keeps one definition of what a flag means instead of two that can
    disagree.
    """
    import tempfile
    with tempfile.NamedTemporaryFile('w', suffix='.json',
                                     delete=False) as fh:
        json.dump(raw, fh)
        tmp = Path(fh.name)
    try:
        return {str(c.file): c.flags
                for c in parse_compile_commands(tmp, tree_root=tree_root,
                                                corpus_root=corpus_root)}
    finally:
        tmp.unlink(missing_ok=True)


def _tree_expand(text: str, tree_root: Optional[Path | str],
                 corpus_root: Optional[Path | str] = None) -> str:
    """Every placeholder replaced by its root, or refused when it is not said.

    Same rule as :func:`src.compile_commands.parse_compile_commands`'s, and
    for the same reason: a leftover placeholder is resolved as a RELATIVE
    path, so the answer is a plausible path that names nothing.
    """
    from alcorpora.private_protocol import CORPUS, TREE, PLACEHOLDERS, expand_tree
    if not any(p in text for p in PLACEHOLDERS):
        return text
    for ph, root, what in ((TREE, tree_root, 'tree_root'),
                           (CORPUS, corpus_root, 'corpus_root')):
        if ph in text and root is None:
            raise ValueError(
                f'the compile database spells a path with {ph}, the private '
                f'protocol\'s placeholder; say what that is ({what}=...) '
                f'before reading it')
    return expand_tree(text, tree_root, corpus=corpus_root)


def _from_database(cc_path: Path | str,
                  tree_root: Optional[Path | str] = None,
                  corpus_root: Optional[Path | str] = None) -> 'CompileFacts':
    """Read a compile database into the neutral shape.

    This is the ONE place a database is parsed on the conversion side.  It
    used to be parsed twice — once by the front end to take the file list
    and once inside the discover step for the flags — which is also why the
    two consumers could disagree about what it said.
    """
    path = Path(cc_path)
    data = json.loads(path.read_text(encoding='utf-8'))
    # The front end takes EITHER shape, because the protocol IS a compile
    # database superset: f2c reads `compilation` and ignores the rest.  There
    # is deliberately no conversion step between them — a translation from
    # "protocol" to "what the transpiler eats" is a second reader that can
    # drift from the first, and the extra fields would then be load-bearing
    # for the transpiler, which is exactly what they must not be.
    raw = _compilation_of(data)
    parsed = _parse_via_format_parser(path, raw, tree_root, corpus_root)
    entries: dict[str, CompileFact] = {}
    for d in raw:
        file_text = d.get('file')
        if not file_text:
            continue
        directory = Path(_tree_expand(d.get('directory') or '.', tree_root,
                                      corpus_root))
        if not directory.is_absolute():
            directory = path.resolve().parent / directory
        f = Path(_tree_expand(file_text, tree_root, corpus_root))
        if not f.is_absolute():
            f = directory / f
        key = str(f.resolve())
        if key not in parsed:
            continue        # not a Fortran translation unit; not ours
        entries[key] = CompileFact(
            directory=str(directory),
            command=d.get('command') or ' '.join(d.get('arguments') or ()),
            file=key, output=str(d.get('output') or ''),
            flags=parsed[key])

    default, default_set, disagreed = _consensus_default(entries)
    return CompileFacts(
        entries=entries, default=default, provenance='compile-commands',
        conflicts=[], globals=_derive_globals(entries, default),
        default_set=default_set, cc_disagreed=disagreed)


def _consensus_default(entries: dict) -> tuple:
    """The database's corpus-wide answer, where it has one.

    A field the entries disagree about is left unset rather than resolved,
    so a caller's flag about it is not reported as "conflicting with the
    database" about something the database never said as a whole.
    """
    found: dict = {}
    disagreed: set = set()
    for name in _SCALAR_FLAGS:
        vals = []
        for e in entries.values():
            v = getattr(e.flags, name)
            # ``None`` is the parser's "the command line did not mention
            # it" (the booleans are tri-state); that is an absence, not a
            # recorded disagreement.  An explicit ``-fautomatic`` is a real
            # ``False`` and does vote.
            if name in ('fno_automatic', 'finit_local_zero') and v is None:
                continue
            vals.append(v)
        if not vals:
            continue
        val, agreed = _consensus(vals)
        if agreed:
            found[name] = val
        else:
            disagreed.add(name)
    return (
        FileCompileFlags(
            compiler=found.get('compiler') or DEFAULT_COMPILER,
            int_width=found.get('int_width') or DEFAULT_INT_WIDTH,
            real_width=found.get('real_width') or DEFAULT_REAL_WIDTH,
            fno_automatic=bool(found.get('fno_automatic', False)),
            finit_local_zero=bool(found.get('finit_local_zero', False)),
            fixed_format=None,
            include_dirs=[]),
        {k: True for k in found},
        disagreed,
    )


def _derive_globals(entries: dict, default: FileCompileFlags) -> FileCompileFlags:
    """One answer for the cross-file passes, or the default if there is none.

    Derived from the entries so it cannot drift from them.  Where they
    disagree the default stands, because the alternative is picking a side
    — and for LAPACK's mixed-width database that would be 3489 files' worth
    of silent error in whichever direction was not chosen.
    """
    if not entries:
        return replace(default)
    ints = [e.flags.int_width for e in entries.values() if e.flags.int_width]
    reals = [e.flags.real_width for e in entries.values() if e.flags.real_width]
    int_v, int_ok = _consensus(ints) if ints else (None, False)
    real_v, real_ok = _consensus(reals) if reals else (None, False)
    return FileCompileFlags(
        compiler=default.compiler,
        int_width=(int_v if (int_ok and int_v is not None)
                   else default.int_width),
        real_width=(real_v if (real_ok and real_v is not None)
                    else default.real_width),
        fno_automatic=default.fno_automatic,
        finit_local_zero=default.finit_local_zero,
        fixed_format=default.fixed_format,
        include_dirs=list(default.include_dirs),
    )
