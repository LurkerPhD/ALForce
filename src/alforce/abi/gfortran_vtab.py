"""Reference-compiler probe for gfortran's type-bound procedure vtable order.

gfortran lays a derived type's procedure-pointer components (the vtable slots
of its ``__vtype_<module>_<Type>`` type) out in the post-order of the
type-bound-procedure symtree, whose treap priorities come from a
process-global LCG advanced by every symtree inserted while compiling the
module.  That order therefore depends on the module's whole parsed content and
is NOT derivable from the type declaration (measured: adding one unused module
variable changes the slot order).  The one authoritative source is the
reference compiler's own module artifact: the ``.mod`` file it writes records
the vtype's component list in slot order.

This module asks the reference compiler for that artifact, into a temporary
directory (nothing is written into the checkout), and reads the component
order out of it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import gzip
import os
import re
import shutil
import subprocess
import tempfile

from alforce.abi.target import AbiTarget


@dataclass(frozen=True)
class ModuleSource:
    """One Fortran source file that defines modules, with its compile flags."""

    modules: tuple[str, ...]
    path: str
    compiler: str = "gfortran"
    int_width: int = 4
    real_width: int = 4
    include_dirs: tuple[str, ...] = ()
    defines: tuple[str, ...] = ()
    fixed_format: bool | None = None


@dataclass(frozen=True)
class VtabTypeTarget:
    """A derived type whose vtable slot order is wanted."""

    module: str       # lowercased defining module name
    type_name: str    # lowercased Fortran type name
    unique_name: str  # gfortran's hashed unique type string


_VTYPE_HEADER = (
    "_hash", "_size", "_extends", "_def_init", "_copy", "_final", "_deallocate",
)
_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_COMPONENT_RE = re.compile(r"\(\s*\d+\s+'([^']+)'")


def gfortran_vtype_components(text: str, unique_name: str) -> tuple[str, ...] | None:
    """Return the component names of ``__vtype_<unique_name>`` in slot order.

    ``unique_name`` is gfortran's hashed unique type string (see
    ``AbiTarget.gfortran_vtab_unique_name``).  Returns None when the type is
    not present in the module text.
    """
    pat = re.compile(
        r"(?:\(\s*)?\d+\s+'__vtype_" + re.escape(unique_name)
        + r"'\s+'(?:[^']*)'\s+''\s+\d+\s+"
        r"\(\s*\(\s*DERIVED\b[^()]*VTYPE\s*\)",
    )
    m = pat.search(text)
    if m is None:
        return None
    pos = m.end()
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text) or text[pos] != "(":
        return None
    names: list[str] = []
    depth = 0
    i = pos
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "'":
            end = text.find("'", i + 1)
            if end < 0:
                break
            i = end + 1
            continue
        if ch == "(":
            depth += 1
            if depth == 2:
                cm = _COMPONENT_RE.match(text, i)
                if cm is not None:
                    names.append(cm.group(1))
        elif ch == ")":
            depth -= 1
            if depth == 0:
                break
        i += 1
    if not names:
        return None
    if tuple(names[:len(_VTYPE_HEADER)]) == _VTYPE_HEADER:
        names = names[len(_VTYPE_HEADER):]
    return tuple(name.lower() for name in names)


def read_module_text(path: str) -> str:
    """Decode a gfortran module artifact (gzip-compressed since GCC 10)."""
    with open(path, "rb") as fh:
        magic = fh.read(2)
    if magic == b"\x1f\x8b":
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as fh:
            return fh.read()
    with open(path, "rt", encoding="utf-8", errors="replace") as fh:
        return fh.read()


def _topo_order(
    sources: Sequence[ModuleSource],
    module_uses: Mapping[str, set[str]],
) -> list[int]:
    """Indices of *sources* ordered so defining modules compile before users."""
    mod_to_src: dict[str, int] = {}
    for idx, src in enumerate(sources):
        for mod in src.modules:
            mod_to_src.setdefault(mod, idx)
    deps: dict[int, set[int]] = {idx: set() for idx in range(len(sources))}
    for idx, src in enumerate(sources):
        for mod in src.modules:
            for used in module_uses.get(mod, ()):
                dep = mod_to_src.get(used)
                if dep is not None and dep != idx:
                    deps[idx].add(dep)
    order: list[int] = []
    state: dict[int, int] = {}

    def visit(idx: int) -> None:
        mark = state.get(idx, 0)
        if mark == 2:
            return
        if mark == 1:
            return  # USE cycles are not legal Fortran; leave order best-effort
        state[idx] = 1
        for dep in sorted(deps.get(idx, ())):
            visit(dep)
        state[idx] = 2
        order.append(idx)

    for idx in range(len(sources)):
        visit(idx)
    return order


def _needed_sources(
    sources: Sequence[ModuleSource],
    module_uses: Mapping[str, set[str]],
    targets: Sequence[VtabTypeTarget],
) -> set[int]:
    """Source indices needed to compile the modules the targets live in."""
    mod_to_src: dict[str, int] = {}
    for idx, src in enumerate(sources):
        for mod in src.modules:
            mod_to_src.setdefault(mod, idx)
    needed: set[int] = set()
    pending: list[str] = [t.module for t in targets]
    seen: set[str] = set()
    while pending:
        mod = pending.pop()
        if mod in seen:
            continue
        seen.add(mod)
        src_idx = mod_to_src.get(mod)
        if src_idx is not None:
            needed.add(src_idx)
        pending.extend(module_uses.get(mod, ()))
    return needed


def _compile_cmd(fc: str, src: ModuleSource, obj_path: str, mod_dir: str) -> list[str]:
    cmd = [fc]
    compiler = (src.compiler or fc).lower()
    if "gfortran" in compiler:
        cmd.append("-w")
        if src.int_width == 8:
            cmd.append("-fdefault-integer-8")
        if src.real_width == 8:
            cmd.append("-fdefault-real-8")
        if src.fixed_format is True:
            cmd.append("-ffixed-form")
        elif src.fixed_format is False:
            cmd.append("-ffree-form")
    elif "ifort" in compiler or "ifx" in compiler:
        cmd.append("-w")
        if src.int_width == 8:
            cmd.append("-i8")
        if src.real_width == 8:
            cmd.append("-r8")
    cmd.append("-J" if "gfortran" in compiler else "-module")
    cmd.append(mod_dir)
    cmd.extend(["-I", mod_dir])
    for inc in src.include_dirs:
        cmd.extend(["-I", inc])
    cmd.extend(src.defines)
    cmd.extend(["-c", src.path, "-o", obj_path])
    return cmd


def probe_vtab_binding_orders(
    target: AbiTarget,
    compiler: str,
    sources: Sequence[ModuleSource],
    module_uses: Mapping[str, set[str]],
    targets: Sequence[VtabTypeTarget],
    *,
    timeout: float = 60.0,
) -> dict[tuple[str, str], tuple[str, ...]]:
    """Ask the reference compiler for each target type's vtable slot order.

    Compiles the needed module sources into a temporary directory with the
    reference compiler, reads the resulting ``.mod`` files and returns
    ``{(module, type_name): (binding names in slot order)}`` for every target
    whose vtype could be recovered.  Any failure (compiler missing, source
    rejected, unreadable module) simply omits that entry so callers fall back
    to their existing heuristic.
    """
    if "gfortran" not in compiler.lower() or not targets or not sources:
        return {}
    fc = shutil.which(compiler)
    if fc is None:
        return {}
    mod_to_src: dict[str, int] = {}
    for idx, src in enumerate(sources):
        for mod in src.modules:
            mod_to_src.setdefault(mod, idx)
    if not any(t.module in mod_to_src for t in targets):
        return {}
    needed = _needed_sources(sources, module_uses, targets)
    order = [idx for idx in _topo_order(sources, module_uses) if idx in needed]
    results: dict[tuple[str, str], tuple[str, ...]] = {}
    with tempfile.TemporaryDirectory(prefix="alforce-vtab-") as tmp:
        mod_dir = os.path.join(tmp, "mods")
        obj_dir = os.path.join(tmp, "obj")
        os.makedirs(mod_dir)
        os.makedirs(obj_dir)
        for idx in order:
            src = sources[idx]
            obj_path = os.path.join(obj_dir, f"unit{idx}.o")
            cmd = _compile_cmd(fc, src, obj_path, mod_dir)
            try:
                proc = subprocess.run(
                    cmd, cwd=tmp, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=timeout,
                )
            except (OSError, subprocess.SubprocessError):
                continue
            if proc.returncode != 0:
                continue
        for tgt in targets:
            if tgt.module not in mod_to_src:
                continue
            mod_path = os.path.join(mod_dir, f"{tgt.module}.mod")
            if not os.path.isfile(mod_path):
                continue
            try:
                text = read_module_text(mod_path)
            except OSError:
                continue
            comps = gfortran_vtype_components(text, tgt.unique_name)
            if comps is None:
                continue
            slot_names = tuple(
                name for name in comps
                if _IDENT_RE.match(name) and not name.startswith("_")
            )
            if slot_names:
                results[(tgt.module, tgt.type_name)] = slot_names
    return results
