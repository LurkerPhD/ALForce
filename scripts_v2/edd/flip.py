"""The EDD flip: which units this build compiles as Fortran, which as C++.

PDD (ALCorpora) normalizes a project into a protocol where each unit is just
what it is — a Fortran unit, a C unit — and builds ALL of them.  Flipping a
unit to its converted form is not a fact about the project; it is a step of
the incremental replacement flow, so it lives HERE, in EDD.

A protocol may carry TWO entries for one stem — the Fortran source and its
generated C++ — and the state table says which form this build takes.  These
are the pure functions the builder calls to turn (protocol, state table) into
the single-form protocol that ALCorpora's `flat_cmake` replays.

The layering rule (a converted unit emits no Fortran `.mod`, so a provider
whose consumers are still Fortran cannot be converted yet) is why
`reconcile_state` exists: a state table is an INPUT to the flow, not a
promise, and an unreachable entry is demoted rather than reported.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from alcorpora.private_protocol import (CompileEntry, Protocol, ProtocolError,
                                        canonical_stem)

#: The states that mean "this unit has been converted".  ONE definition.
CONVERTED_STATES = ('PASS', 'WIP')


class ClosureWarning(UserWarning):
    """A state entry that the module graph cannot honour was demoted."""


def variants_of(protocol: Protocol) -> dict[str, dict[str, list[CompileEntry]]]:
    """``{stem: {language: [entry, ...]}}`` — the forms of a unit.

    A LIST per form, not one entry: a stem may hold SEVERAL units of one
    language.  A source the build compiles twice with different flags is two
    translation units with two objects — the build's own first shape of this
    is PIC for a shared library against the plain build for a static one
    (measured on a corpus that builds ``lib.a`` and ``lib.so`` from one
    tree).  Keeping one entry per (stem, language) drops the other, and the
    build generated from the selection then links an object nothing makes
    (``ar: .../x.c.o: No such file or directory``).

    The state table still speaks PER STEM, because a conversion decision is
    about a unit, not about one of its builds: every entry of the chosen
    language takes the state.
    """
    out: dict[str, dict[str, list[CompileEntry]]] = {}
    for e in protocol.compilation:
        out.setdefault(e.stem, {}).setdefault(e.language or 'fortran',
                                              []).append(e)
    return out


def _comps(text: str) -> list[str]:
    """A stem or state key as lower-cased path components, extension off."""
    return canonical_stem(text).split('/')


def _is_suffix(stem_comps: list[str], key_comps: list[str]) -> bool:
    """Whether *stem_comps* ENDS WITH *key_comps* (component-wise).

    Component-wise, not string-wise: ``a/lsame`` must not match ``bla/lsame``.
    """
    if len(key_comps) > len(stem_comps):
        return False
    return stem_comps[len(stem_comps) - len(key_comps):] == key_comps


def _state_for_stems(state: dict[str, str], by_stem: dict) -> dict[str, str]:
    """*state*, keyed the way :func:`select` looks it up.

    A state key names ONE unit, and it is matched to the stem whose path ENDS
    WITH the key's path (``source/bd/dpdcbd`` ends with ``bd/dpdcbd``), not by
    basename alone.  A basename is not an identity: a corpus vendored with a
    library it also builds itself has TWO ``idamax`` stems — its own
    (``Binaries/lapack/…/idamax``) and the vendored one
    (``submodules/lapack/…/idamax``) — and a basename match applies the own
    unit's state to the vendored stem too.  The conversion set is narrowed to
    the corpus's OWN units (``own_roots``), so the vendored stem was never
    converted, and the build then asks for a ``.cpp`` nobody wrote (measured:
    MYSTRAN's ``submodules/lapack/BLAS/SRC/idamax.cpp``).

    A key matching SEVERAL stems by full suffix is a genuine ambiguity (the
    same path under two roots); those all take the state, which is what the
    previous basename rule did for every case, correctly or not.  A key that
    matches none by suffix falls back to the basename set, for a corpus whose
    key carries leading directories the stem does not.
    """
    if not state:
        return {}
    by_tail: dict[str, list[tuple[str, list[str]]]] = {}
    for stem in by_stem:
        comps = [c.lower() for c in _comps(stem)]
        by_tail.setdefault(comps[-1], []).append((stem, comps))
    out: dict[str, str] = {}
    for key, value in state.items():
        kc = [c.lower() for c in _comps(key)]
        cands = by_tail.get(kc[-1], ())
        picks = [stem for stem, comps in cands if _is_suffix(comps, kc)]
        if not picks:
            picks = [stem for stem, _ in cands]
        for stem in picks:
            out[stem] = value
    return out


def object_name_for(stem: str, language: str) -> str:
    """The object one form of *stem* builds, as a CMake target knows it.

    The two forms must NOT share a name: a shared one makes a flip rebuild the
    unit every time and lets a stale object from the other form answer.
    """
    suffix = '.cpp.o' if language == 'cpp' else '.f.o'
    return f'{stem}{suffix}'


@dataclass
class Reconciled:
    """A state table with its unreachable entries returned to Fortran."""

    state: dict[str, str] = field(default_factory=dict)
    demoted: list[str] = field(default_factory=list)
    messages: list[str] = field(default_factory=list)


def reconcile_state(protocol: Protocol, state: dict[str, str],
                    *, default: str = 'fortran') -> Reconciled:
    """*state* with every unreachable conversion demoted, and why.

    A converted unit emits no Fortran ``.mod``, so a unit a still-Fortran unit
    ``use`` s can only be converted once its Fortran consumers are gone.  A
    state asking to convert such a provider is not an error to report — it is
    an entry to bring back to ``TODO`` so the build is one that can exist.
    Iterated to a fixed point: demoting a provider can un-convert a unit whose
    own module another still-Fortran unit needed.
    """
    out = dict(state)
    demoted: list[str] = []
    messages: list[str] = []
    by_stem = variants_of(protocol)
    provider: dict[str, str] = {}
    for stem, forms in by_stem.items():
        for entries in forms.values():
            for entry in entries:
                for mod in entry.provides:
                    provider.setdefault(mod.lower(), stem)
    for _ in range(len(by_stem) + 1):
        from_state = _state_for_stems(out, by_stem)
        converted = {s for s in by_stem
                     if from_state.get(s) in CONVERTED_STATES}
        offenders: list[str] = []
        for stem, forms in by_stem.items():
            if stem in converted:
                continue                       # it stays Fortran; the victim
            for entries in forms.values():
                for entry in entries:
                    for mod in entry.uses:
                        owner = provider.get(mod.lower())
                        if owner is not None and owner in converted:
                            offenders.append(owner)
        if not offenders:
            break
        for stem in offenders:
            out[stem] = default if default != 'fortran' else 'TODO'
            demoted.append(stem)
        messages.append(
            f'{len(set(offenders))} unit(s) demoted to TODO: a module they '
            f'provide is still used by Fortran units that are not converted '
            f'in this state ({", ".join(sorted(set(offenders))[:3])}'
            + (', ...' if len(set(offenders)) > 3 else '') + ')')
    return Reconciled(state=out, demoted=sorted(set(demoted)),
                      messages=messages)


@dataclass
class Selection:
    """The single-form units this build compiles, plus anything unresolved."""

    entries: list[CompileEntry] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)

    def as_protocol(self, source: Protocol) -> Protocol:
        """*source* narrowed to the chosen units (products etc. unchanged)."""
        return Protocol(
            compilation=list(self.entries),
            products=list(source.products),
            generated_inputs=list(source.generated_inputs),
            own_roots=tuple(source.own_roots),
            tests=list(source.tests),
            support_files=list(source.support_files),
            build=dict(source.build),
        )


def select(protocol: Protocol, state: dict[str, str],
           *, default: str = 'fortran') -> Selection:
    """Each stem's form, from the state table.

    The state table is keyed by a source path WITH its extension; the protocol
    by the extension-independent stem, so the comparison drops the extension
    and matches on the tail.

    A stem the state NAMES with no such form is REPORTED, not silently built
    as the other.  A stem it does NOT name and that has only one form keeps
    that form — silence is not a request to convert.
    """
    by_stem = variants_of(protocol)
    from_state = _state_for_stems(state, by_stem)

    chosen: list[CompileEntry] = []
    missing: list[str] = []
    for stem, forms in by_stem.items():
        named = stem in from_state
        want = 'cpp' if from_state.get(stem) in CONVERTED_STATES else default
        entries = forms.get(want)
        if entries is None:
            if not named and len(forms) == 1:
                chosen.extend(next(iter(forms.values())))
                continue
            other = 'fortran' if want == 'cpp' else 'cpp'
            alt = forms.get(other)
            if alt is None:
                raise ProtocolError(f'{stem} has no entry in either form')
            missing.append(
                f'{stem}: the state wants {want} and the protocol has only '
                f'{other}')
            chosen.extend(alt)
            continue
        # EVERY unit of the chosen form, not one: a stem may hold several
        # (one source built with two flag sets is two units and two objects),
        # and the build generated from this selection must compile all of
        # them or a product ends up naming an object nothing makes.
        chosen.extend(entries)
    return Selection(entries=chosen, missing=missing)


def closure_violations(protocol: Protocol, state: dict[str, str]) -> list[str]:
    """States where a Fortran unit's module is provided by a converted one.

    A converted unit emits no Fortran ``.mod``, so if a unit still compiles as
    Fortran and ``use`` s a module, its provider must still compile as
    Fortran — that is what lets the module graph be handed to the build system
    instead of reimplemented.
    """
    by_stem = variants_of(protocol)
    from_state = _state_for_stems(state, by_stem)
    provider: dict[str, str] = {}
    for e in protocol.compilation:
        for mod in e.provides:
            provider.setdefault(mod.lower(), e.stem)
    converted = {s for s in by_stem if from_state.get(s) in CONVERTED_STATES}
    out: list[str] = []
    for stem in by_stem:
        if stem in converted:
            continue
        for entries in by_stem[stem].values():
            for e in entries:
                for mod in e.uses:
                    owner = provider.get(mod.lower())
                    if owner is not None and owner in converted:
                        out.append(
                            f'{stem} (Fortran) uses module {mod!r}, provided '
                            f'by {owner}, which is converted in this state')
    return out
