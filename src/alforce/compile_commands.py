"""Parsing for standard ``compile_commands.json`` files.

The format is intentionally small: alforce only consumes the file list,
the compiler identity, include paths, integer/real default widths, and the
SAVE-related flag.  Everything else in a compiler command is ignored so a
project can keep its normal CMake/Ninja export without duplicating a
alforce-specific manifest.
"""

from __future__ import annotations

import json
import shlex
import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from alforce.tree_anchor import CORPUS, TREE, PLACEHOLDERS, expand_tree

FORTRAN_EXTS = {'.f', '.f77', '.for', '.f90', '.f95', '.f03', '.f08',
                '.F', '.F77', '.FOR', '.F90', '.F95', '.F03', '.F08'}


@dataclass
class FileCompileFlags:
    """Compiler flags relevant to alforce conversion for one file."""
    compiler: str = "gfortran"
    int_width: int = 4
    real_width: int = 4
    #: ``None`` when the command line did not mention the flag, exactly as
    #: ``fixed_format`` below.  The two states are different facts: a
    #: command that said ``-fautomatic`` turned SAVE off, while one that
    #: said nothing leaves the corpus-wide declaration in force — and a
    #: plain ``bool`` makes them the same value, so a silent entry would
    #: shadow the global (measured, MYSTRAN: ``--fno-automatic`` in its
    #: config, ``-fno-automatic`` on 0 of its 3347 protocol entries).
    fno_automatic: bool | None = None
    finit_local_zero: bool | None = None
    fixed_format: bool | None = None
    cpp: bool | None = None
    include_dirs: list[str] = field(default_factory=list)
    #: The macro operations this unit was compiled with, as written
    #: (``-DNAME`` / ``-DNAME=value`` / ``-UNAME``), in command-line order.
    #:
    #: Read from the entry's PREPROCESS edge when the build has one, because
    #: that is the step the defines belong to: CMake's scanned Fortran takes
    #: its ``DEFINES`` on the preprocess edge and only ``FLAGS`` on the
    #: compile edge, so a reader that scanned ``command`` alone would find
    #: none.  ``-U`` is kept beside ``-D`` rather than folded into a set
    #: because order is meaning (``-DX -UX`` is not ``-UX -DX``).
    defines: list[str] = field(default_factory=list)
    module_dir: str | None = None

    def as_dict(self) -> dict:
        return {
            "compiler": self.compiler,
            "int_width": self.int_width,
            "real_width": self.real_width,
            "fno_automatic": self.fno_automatic,
            "finit_local_zero": self.finit_local_zero,
            "fixed_format": self.fixed_format,
            "cpp": self.cpp,
            "include_dirs": list(self.include_dirs),
            "defines": list(self.defines),
            "module_dir": self.module_dir,
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'FileCompileFlags':
        return cls(
            compiler=data.get('compiler', 'gfortran'),
            int_width=data.get('int_width', 4),
            real_width=data.get('real_width', 4),
            fno_automatic=data.get('fno_automatic'),
            finit_local_zero=data.get('finit_local_zero'),
            fixed_format=data.get('fixed_format'),
            cpp=data.get('cpp'),
            include_dirs=list(data.get('include_dirs', [])),
            defines=list(data.get('defines', [])),
            module_dir=data.get('module_dir'),
        )


@dataclass
class CompileCommand:
    file: Path
    directory: Path
    flags: FileCompileFlags


def _macro_operations(command: str) -> list[str]:
    """The ``-D``/``-U`` tokens of *command*, in order, operands attached.

    ``-D NAME`` and ``-DNAME`` both occur in real command lines (the
    attached form is the common one, the separated form survives from
    hand-written makefiles), and a scan that understood only the attached
    form would report that a unit defined nothing.
    """
    try:
        argv = shlex.split(command)
    except ValueError:
        return []
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ('-D', '-U') and i + 1 < len(argv):
            out.append(tok + argv[i + 1])
            i += 2
            continue
        if tok.startswith(('-D', '-U')) and len(tok) > 2:
            out.append(tok)
        i += 1
    return out


def _compiler_from_argv0(argv0: str) -> str:
    base = Path(argv0).name.lower()
    if 'ifort' in base or 'ifx' in base:
        return 'ifort'
    if 'gfortran' in base:
        return 'gfortran'
    return 'gfortran'


def _tree_expand(text: str, tree_root: Path | str | None,
                 path: Path, corpus_root: Path | str | None = None) -> str:
    """Every placeholder in *text* replaced by its root, or refused.

    The placeholders are the protocol's, and the values they stand for are the
    caller's to supply — the protocol cannot say them without pinning itself
    to one machine.  ``${TREE}`` is what the build PRODUCES (the tree it was
    captured from); ``${CORPUS}`` is what it only READS (the corpus checkout
    the protocol sits beside).  Each is refused rather than passed through
    when nobody says, because a leftover placeholder is resolved as a
    RELATIVE path and produces a path that looks plausible and names nothing.
    """
    if not any(p in text for p in PLACEHOLDERS):
        return text
    for placeholder, root, what in ((TREE, tree_root, 'tree_root'),
                                    (CORPUS, corpus_root, 'corpus_root')):
        if placeholder in text and root is None:
            raise ValueError(
                f'{path.name} spells a path with {placeholder}, which is the '
                f'private protocol\'s placeholder for '
                + ('the tree it was captured from' if placeholder == TREE else
                   'the corpus checkout it sits beside')
                + f'; say what that is ({what}=...) before reading it as a '
                f'compile database — resolving it as a relative path produces '
                f'a path that names nothing')
    return expand_tree(text, tree_root, corpus=corpus_root)


def _entries_of(data: object) -> list:
    """The compile entries, from either shape this reader accepts.

    The standard format is a bare array.  The private protocol is an object
    whose ``compile_commands`` holds that same array — it is a SUPERSET of
    this format, so pointing the transpiler at a protocol must work by reading
    this field and ignoring the rest, with no conversion step in between.

    ``compilation`` is the pre-rename spelling of the same element and is
    still READ (the protocol loader accepts it too), so a file written before
    the rename loads without being re-admitted.

    Taking both here rather than at each call site is what keeps ONE reader:
    when the front end normalized and this function did not, the discover
    step re-parsed the raw file and died on the object's keys.
    """
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        comp = data.get('compile_commands')
        if not isinstance(comp, list):
            comp = data.get('compilation')
        if isinstance(comp, list):
            return comp
        raise ValueError(
            "a JSON object with no 'compile_commands' array is neither a "
            "compile database nor a protocol")
    raise ValueError(f'expected a compile database or a protocol, '
                     f'got {type(data).__name__}')


def parse_compile_commands(path: Path, *,
                           tree_root: Path | str | None = None,
                           corpus_root: Path | str | None = None,
                           ) -> list[CompileCommand]:
    """Parse a compile database OR a protocol; return only Fortran entries.

    *tree_root* is what ``${TREE}`` means.  A protocol spells a path under
    the tree it was captured from with that placeholder — which is what
    makes it replayable somewhere else — and the standard format has no
    such spelling, so a reader that has never seen it resolves the operand
    against the entry's ``directory`` instead:

        file      ``${TREE}/BLAS/SRC/.../isamax_64.f``
        directory ``${TREE}/.``
        -> ``<capture>/build_lapack/${TREE}/${TREE}/BLAS/.../isamax_64.f``

    Measured on the real corpora: LAPACK 3489 of 6794 entries, MYSTRAN 570
    files and 11282 include directories named paths that do not exist — and
    a scan that finds nothing reports a clean, empty corpus rather than an
    error.  A caller that does not say what the placeholder means therefore
    gets a REFUSAL, not a resolution: there is no right answer to guess.
    """
    raw = _entries_of(json.loads(path.read_text(encoding='utf-8')))
    commands: list[CompileCommand] = []
    for entry in raw:
        file_text = entry.get('file')
        if not file_text:
            continue
        directory = Path(_tree_expand(entry.get('directory') or '.',
                                      tree_root, path, corpus_root))
        if not directory.is_absolute():
            directory = path.resolve().parent / directory
        file = Path(_tree_expand(file_text, tree_root, path, corpus_root))
        if not file.is_absolute():
            file = directory / file
        if file.suffix not in FORTRAN_EXTS:
            continue

        args = entry.get('arguments')
        if args is None:
            command = entry.get('command')
            if not command:
                continue
            args = shlex.split(command)
        else:
            args = list(args)

        flags = FileCompileFlags()
        if args:
            flags.compiler = _compiler_from_argv0(str(args[0]))
        # Macro operations come from the PREPROCESS edge when the build has
        # one: CMake's scanned Fortran puts the target's ``DEFINES`` on the
        # preprocess command and leaves them off the compile command, so a
        # scan of ``command`` alone reports "this unit defined nothing" for a
        # build that defined plenty.  The compile edge is the fallback, for
        # the one-step builds that spell their defines there.
        pre_args = entry.get('preprocess')
        if pre_args:
            try:
                pre_tokens = shlex.split(str(pre_args))
            except ValueError:
                pre_tokens = []
            flags.defines.extend(_macro_operations(str(pre_args)))
            for tok in pre_tokens:
                if tok in ('-cpp', '-fpp'):
                    flags.cpp = True
                elif tok in ('-nocpp', '-nofpp'):
                    flags.cpp = False
        else:
            flags.defines.extend(_macro_operations(
                ' '.join(args)))
        # Compiler flags are scanned in order; later flags win, matching
        # gfortran/ifort command-line semantics for repeated options.
        i = 0
        while i < len(args):
            arg = args[i]
            if arg in ('-i8', '-fdefault-integer-8'):
                flags.int_width = 8
            elif arg in ('-i4', '-fdefault-integer-4'):
                flags.int_width = 4
            elif arg in ('-r8', '-fdefault-real-8'):
                flags.real_width = 8
            elif arg in ('-r4', '-fdefault-real-4'):
                flags.real_width = 4
            elif arg in ('-fno-automatic', '-save'):
                flags.fno_automatic = True
            elif arg in ('-fautomatic'):
                flags.fno_automatic = False
            elif arg == '-finit-local-zero':
                flags.finit_local_zero = True
            elif arg in ('-ffixed-form', '-fixed'):
                flags.fixed_format = True
            elif arg in ('-ffree-form', '-free'):
                flags.fixed_format = False
            elif arg in ('-cpp', '-fpp'):
                flags.cpp = True
            elif arg in ('-nocpp', '-nofpp'):
                flags.cpp = False
            elif arg.startswith('-J') and (len(arg) > 2 or i + 1 < len(args)):
                if arg == '-J':
                    i += 1
                    target = args[i]
                else:
                    target = arg[2:]
                mod = Path(_tree_expand(target, tree_root, path, corpus_root))
                flags.module_dir = str((directory / mod).resolve())
            elif arg.startswith('-I') and len(arg) > 2:
                inc = Path(_tree_expand(arg[2:], tree_root, path, corpus_root))
                flags.include_dirs.append(
                    str(inc if inc.is_absolute() else directory / inc))
            elif arg == '-I' and i + 1 < len(args):
                i += 1
                inc = Path(_tree_expand(args[i], tree_root, path, corpus_root))
                flags.include_dirs.append(
                    str(inc if inc.is_absolute() else directory / inc))
            i += 1

        commands.append(CompileCommand(file=file.resolve(),
                                      directory=directory.resolve(),
                                      flags=flags))
    return commands


def compile_command_map(path: Path, *,
                        tree_root: Path | str | None = None,
                        corpus_root: Path | str | None = None,
                        ) -> dict[str, FileCompileFlags]:
    """Return ``{absolute source path: FileCompileFlags}``.

    The two roots are the caller's, exactly as they are for
    :func:`parse_compile_commands`: a protocol spells its paths with the
    placeholders and nobody but the caller can say what they mean.
    """
    return {str(c.file): c.flags
            for c in parse_compile_commands(path, tree_root=tree_root,
                                            corpus_root=corpus_root)}


def compile_command_maps(
    path: Path, *, tree_root: Path | str | None = None,
    corpus_root: Path | str | None = None,
    abi: tuple[int, int] | None = None,
) -> tuple[dict[str, FileCompileFlags], dict[str, tuple[dict[str, object], ...]]]:
    """Read per-file legacy flags and every declared macro candidate set.

    The flag map retains its historical one-entry-per-file behavior for the
    legacy pipeline when *abi* is ``None``.  When *abi* is given as
    ``(int_width, real_width)``, entries matching that ABI take precedence for
    each file so dual-ABI shards keep their own per-file flags (files with no
    entry for *abi*, such as cross-shard ``USE`` providers, fall back to their
    declared entry).  The candidate map is separate source input: it preserves
    every distinct macro operation set declared for that source file and
    never selects the current compile command as the source variant.
    """
    commands = parse_compile_commands(
        path, tree_root=tree_root, corpus_root=corpus_root)
    source_digest = hashlib.sha256(path.read_bytes()).hexdigest()
    flags_by_path: dict[str, FileCompileFlags] = {}
    matched_abi: set[str] = set()
    candidate_ops: dict[str, set[tuple[str, tuple[str, ...]]]] = {}
    for command in commands:
        file_key = str(command.file)
        matches_abi = (
            abi is not None
            and (command.flags.int_width, command.flags.real_width) == abi
        )
        if matches_abi:
            flags_by_path[file_key] = command.flags
            matched_abi.add(file_key)
        elif file_key not in matched_abi:
            flags_by_path[file_key] = command.flags
        candidate_ops.setdefault(file_key, set()).add(
            (command.flags.compiler, tuple(command.flags.defines)))
    candidates_by_path: dict[str, tuple[dict[str, object], ...]] = {}
    for file_key, operation_sets in candidate_ops.items():
        records: list[dict[str, object]] = []
        for compiler, operations in sorted(operation_sets):
            digest = hashlib.sha256(repr((file_key, compiler, operations)).encode(
                "utf-8")).hexdigest()
            records.append({
                "candidate_set_id": digest,
                "compiler": compiler,
                "operations": operations,
                "candidate_source_kind": "compile_commands",
                "candidate_source_path": str(path.resolve()),
                "candidate_source_digest": source_digest,
                "candidate_universe_complete": False,
            })
        candidates_by_path[file_key] = tuple(records)
    return flags_by_path, candidates_by_path
