"""Parsing for standard ``compile_commands.json`` files.

The format is intentionally small: deepf2c only consumes the file list,
the compiler identity, include paths, integer/real default widths, and the
SAVE-related flag.  Everything else in a compiler command is ignored so a
project can keep its normal CMake/Ninja export without duplicating a
deepf2c-specific manifest.
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from pathlib import Path

FORTRAN_EXTS = {'.f', '.f77', '.for', '.f90', '.f95', '.f03', '.f08',
                '.F', '.F77', '.FOR', '.F90', '.F95', '.F03', '.F08'}


@dataclass
class FileCompileFlags:
    """Compiler flags relevant to deepf2c conversion for one file."""
    compiler: str = "gfortran"
    int_width: int = 4
    real_width: int = 4
    fno_automatic: bool = False
    finit_local_zero: bool = False
    fixed_format: bool | None = None
    include_dirs: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "compiler": self.compiler,
            "int_width": self.int_width,
            "real_width": self.real_width,
            "fno_automatic": self.fno_automatic,
            "finit_local_zero": self.finit_local_zero,
            "fixed_format": self.fixed_format,
            "include_dirs": list(self.include_dirs),
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'FileCompileFlags':
        return cls(
            compiler=data.get('compiler', 'gfortran'),
            int_width=data.get('int_width', 4),
            real_width=data.get('real_width', 4),
            fno_automatic=bool(data.get('fno_automatic', False)),
            finit_local_zero=bool(data.get('finit_local_zero', False)),
            fixed_format=data.get('fixed_format'),
            include_dirs=list(data.get('include_dirs', [])),
        )


@dataclass
class CompileCommand:
    file: Path
    directory: Path
    flags: FileCompileFlags


def _compiler_from_argv0(argv0: str) -> str:
    base = Path(argv0).name.lower()
    if 'ifort' in base or 'ifx' in base:
        return 'ifort'
    if 'gfortran' in base:
        return 'gfortran'
    return 'gfortran'


def parse_compile_commands(path: Path) -> list[CompileCommand]:
    """Parse a compile_commands.json file and return only Fortran entries."""
    raw = json.loads(path.read_text(encoding='utf-8'))
    commands: list[CompileCommand] = []
    for entry in raw:
        file_text = entry.get('file')
        if not file_text:
            continue
        directory = Path(entry.get('directory') or '.')
        if not directory.is_absolute():
            directory = path.resolve().parent / directory
        file = Path(file_text)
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
            elif arg.startswith('-I') and len(arg) > 2:
                inc = Path(arg[2:])
                flags.include_dirs.append(
                    str(inc if inc.is_absolute() else directory / inc))
            elif arg == '-I' and i + 1 < len(args):
                i += 1
                inc = Path(args[i])
                flags.include_dirs.append(
                    str(inc if inc.is_absolute() else directory / inc))
            i += 1

        commands.append(CompileCommand(file=file.resolve(),
                                      directory=directory.resolve(),
                                      flags=flags))
    return commands


def compile_command_map(path: Path) -> dict[str, FileCompileFlags]:
    """Return ``{absolute source path: FileCompileFlags}``."""
    return {str(c.file): c.flags for c in parse_compile_commands(path)}
