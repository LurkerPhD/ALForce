"""A compile database that also knows how to link.

f2c needs one thing from a build: the compile database.  Everything it
converts is described by a per-file command, a working directory, a source
and an object, and that is the whole of the cc format.

The FLOW needs more, and none of it can be recovered from a compile
database:

* which units provide a Fortran module and which use one — a converted unit
  emits no ``.mod``, so a mixed build is only schedulable if that graph is
  known before anything is compiled;
* what the LINK products are, what goes into each, and in what order;
* which sources have to be GENERATED before any of it can compile.

So this is the compile database as a **superset** rather than a second file
beside it.  A consumer that understands only cc reads the four standard
fields and ignores the rest (:meth:`CompileEntry.as_compile_command`), and
a plain ``compile_commands.json`` is the legal weak form of a protocol
(:meth:`Protocol.from_compile_commands`) whose compilation half is exact
and whose products half is empty — so a consumer that needs a link line
fails loudly instead of inventing one.

The concept the flow side rests on is the **extension-independent stem**
(:func:`canonical_stem`).  Flipping a unit between its Fortran and C++ forms
must keep it the same link member: ``isamax.f`` and ``isamax.cpp`` are one
unit, and a key that carries the extension cannot say that — after the flip
the link line would name a member nobody builds, and the build would fail
with an undefined reference to a symbol that has no file to point at.
"""

from __future__ import annotations

import gzip
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Sequence

#: The one protocol version this code reads.  A file from another version is
#: refused rather than coerced: the format is the contract between the
#: onboarding skill and the flow, and guessing at a newer one would produce
#: a build that is subtly not what the file describes.
PROTOCOL_VERSION = 1

#: The placeholder for "the tree this protocol was built in".
#:
#: A real build records absolute paths, so a protocol captured from one tree
#: and used in another would generate sources into the OLD tree — leaving
#: its own tree empty and then failing to compile a file that does exist,
#: just not where it is written down.
TREE = '${TREE}'

_ANY_SUFFIX = re.compile(r'\.[A-Za-z][A-Za-z0-9]*$')


class ProtocolError(ValueError):
    """A protocol that cannot be read as one."""


# ── stem identity ─────────────────────────────────────────────

def canonical_stem(stem: str) -> str:
    """The extension-independent identity of a translation unit.

    ``SRC/isamax.f`` and ``SRC/isamax.cpp`` are the same unit and the same
    link member, so the extension comes off.  Case is KEPT: Fortran is
    case-insensitive to the compiler but the build system's object naming is
    not, and normalizing here would make two units that a build keeps
    distinct collide.

    Only a TRAILING extension comes off, and only one: a directory with a
    dot in its name is part of the path.
    """
    return _ANY_SUFFIX.sub('', stem)


# ── ${TREE} ───────────────────────────────────────────────────

def check_tree_invariant(text: str) -> str | None:
    """``None`` when *text* may hold placeholders, else why it may not.

    ``$`` is reserved, so a bare one is a malformed placeholder rather than
    a literal — it is indistinguishable from an escaping mistake and would
    expand into something nobody wrote.  A literal dollar is spelled ``$$``.

    Scanned character by character rather than with a pattern: a regex
    cannot skip an escape pair, so on ``a$$b`` it would examine the second
    ``$`` (which is followed by ``b``) and reject a perfectly legal spelling.
    """
    i = 0
    while i < len(text):
        if text[i] != '$':
            i += 1
            continue
        if text[i:i + 2] == '$$':
            i += 2
            continue
        if text[i:i + len(TREE)] == TREE:
            i += len(TREE)
            continue
        return (f'a bare "$" is reserved — write a literal dollar as "$$" '
                f'and the tree placeholder as {TREE!r}')
    return None


def expand_tree(text: str, tree: str | Path) -> str:
    """Replace :data:`TREE` with *tree*, in one left-to-right pass.

    Single-pass on purpose: a ``$`` introduced BY the tree must not be
    rescanned as another placeholder.

    A ``$`` that is neither the placeholder nor an escape is REFUSED rather
    than passed through.  Passing it through is what makes the failure
    silent: the text goes on to a build system or a shell, which spells its
    own variables the same way, reads it as one of theirs, and expands it to
    nothing — so a path loses its root and the build proceeds as if that
    were the answer.  See :func:`check_tree_invariant`, which is the same
    test this applies.
    """
    why = check_tree_invariant(text)
    if why:
        raise ProtocolError(f'cannot expand {text!r}: {why}')
    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i:i + 2] == '$$':
            out.append('$')
            i += 2
        elif text[i:i + len(TREE)] == TREE:
            out.append(str(tree))
            i += len(TREE)
        else:
            out.append(text[i])
            i += 1
    return ''.join(out)


def escape_tree(text: str, tree: str | Path | None = None) -> str:
    """The inverse of :func:`expand_tree`.

    A command recorded verbatim keeps the absolute paths of the tree it was
    captured FROM, so a build generated in a new tree would write its
    generated sources back into the old one.  Capturing re-roots them.

    The match is a whole path component: ``/treehouse`` and ``/tree/xyz``
    are different paths from ``/tree``, and replacing inside them would
    corrupt an unrelated absolute path.
    """
    if tree is None:
        return text.replace('$', '$$')
    prefix = str(tree).rstrip('/')
    if not prefix:
        return text.replace('$', '$$')
    out: list[str] = []
    i = 0
    while i < len(text):
        if text[i:i + 2] == '$$':
            out.append('$$')
            i += 2
            continue
        if text.startswith(prefix, i):
            end = i + len(prefix)
            if end == len(text) or text[end] == '/':
                out.append(TREE)
                i = end
                continue
        if text[i] == '$':
            out.append('$$')
            i += 1
            continue
        out.append(text[i])
        i += 1
    return ''.join(out)


def capture_tree(text: str, tree: str | Path) -> str:
    """Alias for :func:`escape_tree` with a tree, named for its use."""
    return escape_tree(text, tree)


# ── the entries ───────────────────────────────────────────────

@dataclass(frozen=True)
class CompileEntry:
    """One translation unit: the standard four fields plus the superset."""

    directory: str
    #: The command line, as the standard format spells it.  A database MAY
    #: spell it as ``arguments`` instead and a protocol is a SUPERSET of that
    #: format, so a reader that takes one spelling and refuses the other is
    #: not a superset of anything.  Empty here means "the arguments carry it";
    #: a caller that needs a command line asks :meth:`command_line`.
    command: str
    file: str
    output: str = ''
    #: The command line as an ARGUMENT VECTOR, when the database spells it
    #: that way.  Kept as written rather than joined into ``command`` on the
    #: way in: an argument with a space in it is one argument here and two
    #: after a join, and re-splitting to find out which was meant is exactly
    #: the guessing the standard format exists to avoid.
    arguments: tuple[str, ...] = ()
    #: The extension-independent identity; see :func:`canonical_stem`.
    stem: str = ''
    #: Fortran modules this unit DEFINES.  A converted unit defines none,
    #: which is what makes the module graph schedulable.
    provides: tuple[str, ...] = ()
    #: Fortran modules this unit USES.
    uses: tuple[str, ...] = ()
    #: ``'fortran'`` or ``'cpp'`` — which side of the flip this entry is.
    variant: str = ''
    #: The PREPROCESS step, when the build has one.
    #:
    #: A build system may compile a Fortran source in two steps with
    #: different flags — CMake's scanned Fortran takes its defines from
    #: ``DEFINES`` on the preprocess edge and only ``FLAGS`` on the compile
    #: edge.  ``command`` alone is then not enough to reproduce the unit.
    preprocess: str = ''

    def __post_init__(self) -> None:
        # Normalize identity HERE rather than in from_json: a caller
        # constructing an entry directly must reach the same key, or "one
        # spelling for a stem" holds for only one of the two ways in.
        object.__setattr__(self, 'stem', canonical_stem(self.stem))

    def command_line(self) -> str:
        """The command as one line, whichever way it was spelled."""
        if self.command:
            return self.command
        import shlex
        return shlex.join(self.arguments)

    def to_json(self) -> dict:
        out: dict = {'directory': self.directory, 'file': self.file}
        if self.command:
            out['command'] = self.command
        elif self.arguments:
            out['arguments'] = list(self.arguments)
        if self.output:
            out['output'] = self.output
        if self.stem:
            out['stem'] = self.stem
        if self.provides:
            out['provides'] = list(self.provides)
        if self.uses:
            out['uses'] = list(self.uses)
        if self.variant:
            out['variant'] = self.variant
        if self.preprocess:
            out['preprocess'] = self.preprocess
        return out

    @classmethod
    def from_json(cls, d: dict) -> 'CompileEntry':
        # The standard format allows EITHER ``command`` (a string) or
        # ``arguments`` (a vector), and a protocol is its superset — so both
        # are read here.  Refusing the vector spelling made the reader reject
        # a file it claims to be a superset of, which is how the
        # per-file-flags test went from passing to dead.
        args = tuple(str(a) for a in (d.get('arguments') or ()))
        if not d.get('command') and not args:
            raise ProtocolError(
                f'compile entry has neither command nor arguments: {d!r}')
        missing = [k for k in ('directory', 'file') if not d.get(k)]
        if missing:
            raise ProtocolError(
                f'compile entry missing {", ".join(missing)}: {d!r}')
        return cls(
            directory=d['directory'], command=d.get('command') or '',
            arguments=args, file=d['file'],
            output=d.get('output') or '',
            stem=canonical_stem(d.get('stem') or ''),
            provides=tuple(d.get('provides') or ()),
            uses=tuple(d.get('uses') or ()),
            variant=d.get('variant') or '',
            preprocess=d.get('preprocess') or '',
        )

    def as_compile_command(self) -> dict:
        """The entry as a plain ``compile_commands.json`` object.

        This is the projection that makes the protocol a superset: a
        consumer that only understands the standard format reads these and
        ignores the rest.
        """
        return {'directory': self.directory, 'command': self.command_line(),
                'file': self.file, 'output': self.output}


# ── the products ──────────────────────────────────────────────

@dataclass(frozen=True)
class Product:
    """A link product: what it is, and what goes into it."""

    output: str
    kind: str                      # 'archive' | 'exe'
    #: Archive members, as STEMS — so the link line follows the state
    #: instead of pinning the form that happened to be captured.
    members: tuple[str, ...] = ()
    #: An executable's own translation units, as stems.
    objects: tuple[str, ...] = ()
    libs: tuple[str, ...] = ()
    driver: str = ''
    flags: tuple[str, ...] = ()

    def to_json(self) -> dict:
        out: dict = {'output': self.output, 'kind': self.kind}
        for k in ('members', 'objects', 'libs', 'flags'):
            v = getattr(self, k)
            if v:
                out[k] = list(v)
        if self.driver:
            out['driver'] = self.driver
        return out

    @classmethod
    def from_json(cls, d: dict) -> 'Product':
        missing = [k for k in ('output', 'kind') if not d.get(k)]
        if missing:
            raise ProtocolError(
                f'product missing {", ".join(missing)}: {d!r}')
        return cls(output=d['output'], kind=d['kind'],
                   members=tuple(d.get('members') or ()),
                   objects=tuple(d.get('objects') or ()),
                   libs=tuple(d.get('libs') or ()),
                   driver=d.get('driver') or '',
                   flags=tuple(d.get('flags') or ()))


# ── the protocol ──────────────────────────────────────────────

@dataclass
class Protocol:
    """A whole build: its translation units, its products, its generated sources."""

    compilation: list[CompileEntry] = field(default_factory=list)
    products: list[Product] = field(default_factory=list)
    #: Sources that must be GENERATED before anything can compile.  Named
    #: here rather than discovered, because naming a source that does not
    #: exist yet and having nothing to create it is a build that cannot start.
    generated_inputs: list[dict] = field(default_factory=list)
    #: The corpus's OWN source roots, in the protocol's own spelling.
    #:
    #: A corpus is vendored TOGETHER WITH the third-party libraries its build
    #: links, and those are built into ARCHIVE products rather than converted.
    #: WHICH units are the corpus's is a fact about the project, so it is
    #: established where the project is read — by the onboarding skill, from
    #: the build's own products and the inputs its generated sources were made
    #: from — and recorded here.  A consumer that re-derives it from a config
    #: field is computing an answer the protocol already holds, which is how
    #: the same corpus came to be scoped two ways.
    #:
    #: Empty means the corpus declares no narrowing: every unit is its own,
    #: which is the case for a corpus whose build has no vendored libraries.
    own_roots: tuple[str, ...] = ()
    #: The corpus's own TEST registrations, as the build system reports them.
    #:
    #: A build that can be generated must also be RUNNABLE the way the
    #: project runs it, and for a self-verifying corpus that means its test
    #: suite: LAPACK's drivers check their own residuals and the aggregate
    #: table is the corpus's verdict, so a build with no registrations
    #: cannot be verified at all.  Measured: the generated tree built
    #: 7045/7045 objects and the benchmark died in 0.022s with "no CTest
    #: registration", because the registrations live in the project's own
    #: CMakeLists and this generator writes a new one from the protocol.
    #:
    #: Captured through the build system's OWN interface (`ctest
    #: --show-only=json-v1`), never by parsing a generated Testfile: the
    #: file is CMake's internal format and its escapes and ordering are
    #: CMake's.
    tests: list[dict] = field(default_factory=list)
    #: Files the build must HAVE that it does not compile and does not
    #: generate: each is ``{path, content}``, *path* under the tree.
    #:
    #: A test registration names files that are neither units nor build
    #: products — LAPACK's ``lapack_testing.py`` (the suite's own aggregator,
    #: which the project's CMake ``file(COPY)``s into the build) and the eight
    #: ``*_64.in`` inputs its CMake derives from the corpus's own ``.in`` by
    #: substituting output names.  Both are made by CONFIGURE-time CMake, so
    #: neither is a build edge and neither can be recovered from
    #: ``generated_inputs``.
    #:
    #: Carried as CONTENT rather than as a command, because there is no
    #: command: the derivation belongs to the project's CMakeLists and
    #: reimplementing its ``string(REPLACE)`` here would be a second, worse
    #: implementation of something CMake already did.  Measured: 9 files,
    #: ~101 KB — the registry's own inputs, not a copy of the project.
    #:
    #: Only what a test READS is captured.  Its ``-DOUTPUT=`` files are
    #: results and are deliberately absent: writing them would hand the
    #: suite a run it did not perform.
    support_files: list[dict] = field(default_factory=list)
    version: int = PROTOCOL_VERSION
    comment: str = ''

    # ── identity ──────────────────────────────────────────────
    def variants(self) -> dict[str, dict[str, CompileEntry]]:
        """``{stem: {variant: entry}}`` — the pairing a flip needs."""
        out: dict[str, dict[str, CompileEntry]] = {}
        for e in self.compilation:
            out.setdefault(e.stem, {})[e.variant or 'fortran'] = e
        return out

    def stems_by_variant(self, variant: str) -> set[str]:
        return {e.stem for e in self.compilation
                if (e.variant or 'fortran') == variant}

    # ── projections ───────────────────────────────────────────
    def to_compile_commands(self) -> list[dict]:
        """The standard-format view: what a cc-only consumer reads."""
        return [e.as_compile_command() for e in self.compilation]

    @classmethod
    def from_compile_commands(cls, entries: Sequence[dict], *,
                              stems: dict[str, str] | None = None) -> 'Protocol':
        """Adopt a plain compile database as the protocol's weak form.

        A corpus whose build system exports no link information still gets a
        usable protocol: the compilation half is exact and the products half
        is empty (a consumer that needs it must fail loudly rather than
        invent a link line).  *stems* optionally supplies identities the
        database itself cannot express.
        """
        stems = stems or {}
        return cls(compilation=[
            CompileEntry.from_json(
                {**e, 'stem': stems.get(e.get('file', ''), '')})
            for e in entries])

    # ── serde ─────────────────────────────────────────────────
    def to_json(self) -> dict:
        out: dict = {'protocol_version': self.version,
                     'compilation': [e.to_json() for e in self.compilation]}
        if self.products:
            out['products'] = [p.to_json() for p in self.products]
        if self.generated_inputs:
            out['generated_inputs'] = list(self.generated_inputs)
        if self.own_roots:
            out['own_roots'] = list(self.own_roots)
        if self.tests:
            out['tests'] = list(self.tests)
        if self.support_files:
            out['support_files'] = list(self.support_files)
        if self.comment:
            out['comment'] = self.comment
        return out

    @classmethod
    def from_json(cls, d: 'dict | list') -> 'Protocol':
        if isinstance(d, list):          # a bare compile_commands.json
            return cls.from_compile_commands(d)
        if not isinstance(d, dict):
            raise ProtocolError(
                f'protocol must be an object, got {type(d).__name__}')
        ver = d.get('protocol_version', 0)
        if ver != PROTOCOL_VERSION:
            raise ProtocolError(
                f'protocol_version {ver!r} is not {PROTOCOL_VERSION}')
        comp = d.get('compilation')
        if comp is None:
            raise ProtocolError("protocol has no 'compilation' section")
        return cls(
            compilation=[CompileEntry.from_json(e) for e in comp],
            products=[Product.from_json(p) for p in d.get('products') or ()],
            generated_inputs=list(d.get('generated_inputs') or ()),
            own_roots=tuple(d.get('own_roots') or ()),
            tests=list(d.get('tests') or ()),
            support_files=list(d.get('support_files') or ()),
            version=ver,
            comment=d.get('comment') or '',
        )

    def save(self, path: Path | str) -> None:
        """Write the protocol, gzipped when the path says so.

        Worth committing gzipped: a real corpus's protocol is megabytes of
        repeated absolute paths, and it is the input the whole flow is
        reproducible from.
        """
        p = Path(path)
        text = json.dumps(self.to_json(), indent=1, sort_keys=False)
        if str(p).endswith('.gz'):
            with gzip.open(p, 'wt', encoding='utf-8') as fh:
                fh.write(text)
        else:
            p.write_text(text, encoding='utf-8')

    @classmethod
    def load(cls, path: Path | str) -> 'Protocol':
        src = Path(path)
        if str(src).endswith('.gz'):
            with gzip.open(src, 'rt', encoding='utf-8') as fh:
                return cls.from_json(json.load(fh))
        return cls.from_json(json.loads(src.read_text(encoding='utf-8')))

    def problems(self) -> list[str]:
        """Everything wrong with this protocol as written; ``[]`` is valid.

        Deliberately a list rather than a raise: a caller diagnosing an
        onboarding run wants every gap at once, not the first one.
        """
        bad: list[str] = []

        seen: dict[tuple, int] = {}
        for i, e in enumerate(self.compilation):
            for name in ('directory', 'command', 'file', 'output'):
                why = check_tree_invariant(getattr(e, name))
                if why:
                    bad.append(f'compilation[{i}].{name}: {why}')
            key = (e.stem, e.variant or 'fortran')
            if key in seen:
                bad.append(
                    f'compilation[{i}]: stem {e.stem!r} appears twice in '
                    f'variant {key[1]!r} — the two variants of one stem are '
                    f'the point, two of the same one compile twice and '
                    f'archive under one name')
            seen[key] = i

        for i, g in enumerate(self.generated_inputs):
            for name in ('output', 'command'):
                if not g.get(name):
                    bad.append(
                        f'generated_inputs[{i}] has no {name!r} — a rule that '
                        f'names no source cannot be run')

        defined = {e.stem for e in self.compilation}
        for i, p in enumerate(self.products):
            for name in ('output',):
                why = check_tree_invariant(getattr(p, name))
                if why:
                    bad.append(f'products[{i}].{name}: {why}')
            for m in tuple(p.members) + tuple(p.objects):
                if m not in defined:
                    bad.append(
                        f'products[{i}] {p.output} needs {m!r}, which no '
                        f'compile entry defines — from-scratch this is the '
                        f'last and most confusing failure to reach')
        return bad
