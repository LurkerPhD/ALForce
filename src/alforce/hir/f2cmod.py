"""Persistent ``.f2cmod`` module/interface summaries and index for separate compilation.

An ``.f2cmod`` file stores a stripped ``SourceProgram`` (keeping specification
parts, ``ENTRY``/``COMMON``/``BLOCK DATA`` declarations, and ``CONTAINS``
interfaces while discarding executable statement bodies) together with
symbol/dependency metadata, compressed with ``zlib`` over the existing
``source_checkpoint`` schema.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, fields, is_dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any
import zlib

from alforce.hir.semantic_builder import source_scalar_bool, source_scalar_str
from alforce.hir.semantic_values import NodeID
from alforce.hir.source_checkpoint import source_checkpoint_from_data, source_checkpoint_to_data
from alforce.hir.source_model import (
    SourceAlternative,
    SourceChild,
    SourceChoice,
    SourceField,
    SourceNode,
    SourceProgram,
    SourceRootItem,
    SourceSequenceValue,
    SourceToken,
    SourceUnitBodyItem,
    SourceUnitBodyPhase,
    SourceUnitBodySyntax,
)

F2CMOD_VERSION = 3
_F2CMOD_MAGIC = b"F2CM\x00\x03"
_MAX_F2CMOD_UNCOMPRESSED_BYTES = 128 * 1024 * 1024

_INTRINSIC_MODULES = frozenset({
    "iso_fortran_env",
    "iso_c_binding",
    "ieee_arithmetic",
    "ieee_exceptions",
    "ieee_features",
    "omp_lib",
    "omp_lib_kinds",
    "ifport",
})


def _node_tag(node: SourceNode) -> str:
    sp = node.node_id.structural_path
    return str(sp[1]) if len(sp) > 1 else ""


def _scalar_str(node: SourceNode, field_name: str) -> str:
    return source_scalar_str(node, field_name)


def _root_item_contains_entry(
    item: SourceRootItem | SourceToken,
    node_by_id: dict[NodeID, SourceNode],
) -> bool:
    if isinstance(item, SourceChild):
        target = node_by_id.get(item.node_id)
        return target is not None and _node_tag(target) == "EntryStmt"
    if isinstance(item, SourceChoice):
        return any(
            _root_item_contains_entry(sub, node_by_id)
            for alt in item.alternatives
            for sub in alt.items
        )
    return False


def _filter_root_item_for_entries(
    item: SourceRootItem | SourceToken,
    node_by_id: dict[NodeID, SourceNode],
) -> SourceRootItem | None:
    if isinstance(item, SourceChild):
        return item if _root_item_contains_entry(item, node_by_id) else None
    if isinstance(item, SourceChoice):
        kept_alts: list[SourceAlternative] = []
        changed = False
        for alt in item.alternatives:
            kept_subs: list[SourceRootItem] = []
            for sub in alt.items:
                filtered = _filter_root_item_for_entries(sub, node_by_id)
                if filtered is not None:
                    kept_subs.append(filtered)
                else:
                    changed = True
            if kept_subs:
                kept_alts.append(
                    replace(alt, items=tuple(kept_subs)) if len(kept_subs) != len(alt.items) else alt
                )
            elif alt.items:
                changed = True
        if not kept_alts:
            return None
        return replace(item, alternatives=tuple(kept_alts)) if changed else item
    return None


def _strip_unit_body(
    body: SourceUnitBodySyntax,
    node_by_id: dict[NodeID, SourceNode],
) -> SourceUnitBodySyntax:
    kept_exec = tuple(
        filtered
        for item in body.execution_items
        if (filtered := _filter_root_item_for_entries(item, node_by_id)) is not None
    )
    kept_order: list[SourceUnitBodyItem] = []
    for item in body.source_order:
        if item.phase is SourceUnitBodyPhase.EXECUTION:
            filtered = _filter_root_item_for_entries(item.child, node_by_id)
            if filtered is not None:
                kept_order.append(
                    replace(item, child=filtered) if filtered is not item.child else item
                )
        elif item.phase is SourceUnitBodyPhase.GUARDED and item.alternative_phases:
            all_exec = all(
                ph is SourceUnitBodyPhase.EXECUTION
                for ap in item.alternative_phases
                for ph in ap.item_phases
            )
            if all_exec:
                filtered = _filter_root_item_for_entries(item.child, node_by_id)
                if filtered is not None:
                    kept_order.append(
                        replace(item, child=filtered) if filtered is not item.child else item
                    )
            else:
                kept_order.append(item)
        else:
            kept_order.append(item)
    return SourceUnitBodySyntax(
        specification_items=body.specification_items,
        execution_items=kept_exec,
        contained_units=body.contained_units,
        source_directives=body.source_directives,
        source_order=tuple(kept_order),
    )


def _strip_fields(
    node: SourceNode,
    node_by_id: dict[NodeID, SourceNode],
) -> SourceNode:
    tag = _node_tag(node)
    if tag == "BlockData":
        return node
    new_fields: list[SourceField] = []
    changed = False
    for fld in node.fields:
        new_items: list[Any] = []
        fld_changed = False
        for item in fld.items:
            if isinstance(item, SourceUnitBodySyntax):
                stripped = _strip_unit_body(item, node_by_id)
                if stripped != item:
                    fld_changed = True
                new_items.append(stripped)
            else:
                new_items.append(item)
        if fld_changed:
            changed = True
            new_fields.append(replace(fld, items=tuple(new_items)))
        else:
            new_fields.append(fld)
    return replace(node, fields=tuple(new_fields)) if changed else node


def _collect_reachable_node_ids(
    program: SourceProgram,
    node_by_id: dict[NodeID, SourceNode],
) -> set[NodeID]:
    reachable: set[NodeID] = set()
    stack: list[Any] = [sf.root_items for sf in program.files]
    seen_objs: set[int] = set()

    while stack:
        cur = stack.pop()
        if cur is None or isinstance(cur, (str, int, float, bool, bytes)):
            continue
        if isinstance(cur, NodeID):
            if cur not in reachable:
                reachable.add(cur)
                target = node_by_id.get(cur)
                if target is not None:
                    stack.append(target.fields)
            continue
        obj_id = id(cur)
        if obj_id in seen_objs:
            continue
        seen_objs.add(obj_id)
        if isinstance(cur, (tuple, list)):
            stack.extend(cur)
        elif is_dataclass(cur):
            for f in fields(cur):
                stack.append(getattr(cur, f.name))

    return reachable


def strip_source_program_for_f2cmod(program: SourceProgram) -> SourceProgram:
    """Strip executable statement bodies from *program*, keeping specs, ENTRY, COMMON, and BLOCK DATA."""
    orig_by_id = {n.node_id: n for n in program.nodes}
    stripped_nodes = tuple(_strip_fields(n, orig_by_id) for n in program.nodes)
    stripped_by_id = {n.node_id: n for n in stripped_nodes}
    reachable = _collect_reachable_node_ids(program, stripped_by_id)
    pruned_nodes = tuple(n for n in stripped_nodes if n.node_id in reachable)

    # Keep program.files (and program.source_id) intact: deleting individual
    # physical SourceTextEvent lines breaks multi-line continuations and
    # split string literals during canonical_normalized_dag validation.
    return replace(program, nodes=pruned_nodes)


def _walk_root_items(
    items: Sequence[SourceRootItem | SourceToken],
    node_by_id: dict[NodeID, SourceNode],
    *,
    top_level: bool,
    defines_modules: set[str],
    uses_modules: set[str],
    defines_procs: set[str],
    defines_commons: set[str],
    flags: dict[str, bool],
) -> None:
    for item in items:
        if isinstance(item, SourceChoice):
            for alt in item.alternatives:
                _walk_root_items(
                    alt.items,
                    node_by_id,
                    top_level=top_level,
                    defines_modules=defines_modules,
                    uses_modules=uses_modules,
                    defines_procs=defines_procs,
                    defines_commons=defines_commons,
                    flags=flags,
                )
            continue
        if not isinstance(item, SourceChild):
            continue
        node = node_by_id.get(item.node_id)
        if node is None:
            continue
        tag = _node_tag(node)
        if tag in ("Module", "Submodule"):
            name = _scalar_str(node, "name").strip().lower()
            if name:
                defines_modules.add(name)
        elif tag == "Program":
            flags["has_program"] = True
        elif tag == "BlockData":
            flags["is_block_data"] = True
        elif tag in ("Subroutine", "Function") and (
            top_level or source_scalar_bool(node, "is_entry", False)
        ):
            name = (_scalar_str(node, "name") or _scalar_str(node, "base_name")).strip().lower()
            if name:
                defines_procs.add(name)
        elif tag == "EntryStmt":
            name = _scalar_str(node, "name").strip().lower()
            if name:
                defines_procs.add(name)
        elif tag == "UseStmt":
            mname = _scalar_str(node, "module_name").strip().lower()
            if mname and mname not in _INTRINSIC_MODULES:
                uses_modules.add(mname)
        elif tag == "CommonStmt" or (
            tag == "Declaration" and _scalar_str(node, "var_type").strip().upper() == "COMMON"
        ):
            cname = (_scalar_str(node, "common_name") or _scalar_str(node, "block_name")).strip().lower()
            if not cname:
                cname = "__blank__"
            defines_commons.add(cname)

        for fld in node.fields:
            for val in fld.items:
                if isinstance(val, SourceUnitBodySyntax):
                    _walk_root_items(
                        val.specification_items,
                        node_by_id,
                        top_level=False,
                        defines_modules=defines_modules,
                        uses_modules=uses_modules,
                        defines_procs=defines_procs,
                        defines_commons=defines_commons,
                        flags=flags,
                    )
                    _walk_root_items(
                        val.execution_items,
                        node_by_id,
                        top_level=False,
                        defines_modules=defines_modules,
                        uses_modules=uses_modules,
                        defines_procs=defines_procs,
                        defines_commons=defines_commons,
                        flags=flags,
                    )
                    _walk_root_items(
                        val.contained_units,
                        node_by_id,
                        top_level=False,
                        defines_modules=defines_modules,
                        uses_modules=uses_modules,
                        defines_procs=defines_procs,
                        defines_commons=defines_commons,
                        flags=flags,
                    )
                elif isinstance(val, SourceSequenceValue):
                    for sub in val.items:
                        if isinstance(sub, SourceChild):
                            sub_node = node_by_id.get(sub.node_id)
                            if sub_node is not None and _node_tag(sub_node) == "CommonStmt":
                                cname = _scalar_str(sub_node, "block_name").strip().lower() or "__blank__"
                                defines_commons.add(cname)


def extract_f2cmod_symbols(program: SourceProgram) -> dict[str, Any]:
    """Extract module/proc/common/program metadata from *program*."""
    node_by_id = {n.node_id: n for n in program.nodes}
    defines_modules: set[str] = set()
    uses_modules: set[str] = set()
    defines_procs: set[str] = set()
    defines_commons: set[str] = set()
    flags = {"is_block_data": False, "has_program": False}

    for sf in program.files:
        _walk_root_items(
            sf.root_items,
            node_by_id,
            top_level=True,
            defines_modules=defines_modules,
            uses_modules=uses_modules,
            defines_procs=defines_procs,
            defines_commons=defines_commons,
            flags=flags,
        )

    referenced_procs: set[str] = set()
    has_interface_block = False
    for node in program.nodes:
        tag = _node_tag(node)
        if tag == "InterfaceBlock":
            has_interface_block = True
        elif tag == "UseStmt":
            mname = _scalar_str(node, "module_name").strip().lower()
            if mname and mname not in _INTRINSIC_MODULES:
                uses_modules.add(mname)
        elif tag == "CommonStmt" or (
            tag == "Declaration" and _scalar_str(node, "var_type").strip().upper() == "COMMON"
        ):
            cname = (_scalar_str(node, "common_name") or _scalar_str(node, "block_name")).strip().lower() or "__blank__"
            defines_commons.add(cname)
        elif tag in ("Call", "FunctionCall", "VarRef"):
            rname = (_scalar_str(node, "name") or _scalar_str(node, "base_name")).strip().lower()
            if rname:
                referenced_procs.add(rname)

    if has_interface_block:
        from alforce.hir.source_model import SourceTextEvent
        for sf in program.files:
            for ev in sf.events:
                payload = ev.payload
                if isinstance(payload, SourceTextEvent) and payload.tokens:
                    toks = [t.spelling for t in payload.tokens if t.spelling.strip()]
                    if toks and toks[0].isdigit():
                        toks = toks[1:]
                    if toks and toks[0].upper() == "USE":
                        idx_u = 1
                        if idx_u < len(toks) and toks[idx_u] == ",":
                            idx_u += 1
                            while idx_u < len(toks) and toks[idx_u] != "::":
                                idx_u += 1
                            if idx_u < len(toks) and toks[idx_u] == "::":
                                idx_u += 1
                        elif idx_u < len(toks) and toks[idx_u] == "::":
                            idx_u += 1
                        if idx_u < len(toks):
                            mname = toks[idx_u].strip().lower()
                            if (
                                mname
                                and (mname[0].isalpha() or mname[0] == "_")
                                and mname not in _INTRINSIC_MODULES
                                and mname not in defines_modules
                            ):
                                uses_modules.add(mname)

    return {
        "defines_modules": tuple(sorted(defines_modules)),
        "uses_modules": tuple(sorted(uses_modules)),
        "defines_procs": tuple(sorted(defines_procs)),
        "defines_commons": tuple(sorted(defines_commons)),
        "referenced_procs": tuple(sorted(referenced_procs)),
        "is_block_data": flags["is_block_data"],
        "has_program": flags["has_program"],
    }


@dataclass(frozen=True, slots=True)
class F2cModArtifact:
    """Persistent ``.f2cmod`` payload for one Fortran translation unit."""

    source_path: str
    source_sha256: str
    flags: dict[str, Any]
    defines_modules: tuple[str, ...]
    uses_modules: tuple[str, ...]
    defines_procs: tuple[str, ...]
    defines_commons: tuple[str, ...]
    is_block_data: bool
    has_program: bool
    program: SourceProgram
    referenced_procs: tuple[str, ...] = ()
    header_rel_path: str = ""
    artifact_stage: str = "syntax_snapshot"
    version: int = F2CMOD_VERSION


def build_f2cmod_artifact(
    source_path: str,
    source_sha256: str,
    flags: dict[str, Any],
    program: SourceProgram,
    header_rel_path: str = "",
    artifact_stage: str = "syntax_snapshot",
) -> F2cModArtifact:
    """Strip executable bodies from *program* and wrap it into an ``F2cModArtifact``."""
    syms = extract_f2cmod_symbols(program)
    stripped = strip_source_program_for_f2cmod(program)
    return F2cModArtifact(
        source_path=source_path,
        source_sha256=source_sha256,
        flags=dict(flags),
        defines_modules=syms["defines_modules"],
        uses_modules=syms["uses_modules"],
        defines_procs=syms["defines_procs"],
        defines_commons=syms["defines_commons"],
        is_block_data=syms["is_block_data"],
        has_program=syms["has_program"],
        program=stripped,
        referenced_procs=syms["referenced_procs"],
        header_rel_path=header_rel_path,
        artifact_stage=artifact_stage,
    )


def is_f2cmod_fresh(artifact: F2cModArtifact) -> bool:
    """Verify disk source digest matches ``artifact.source_sha256`` when applicable."""
    if len(artifact.source_sha256) == 64 and artifact.source_path and os.path.isfile(artifact.source_path):
        try:
            disk_sha = hashlib.sha256(Path(artifact.source_path).read_bytes()).hexdigest()
        except OSError:
            return False
        return disk_sha == artifact.source_sha256
    return True


def write_f2cmod(path: Path, artifact: F2cModArtifact) -> None:
    """Serialize and zlib-compress *artifact* to *path* using bounded JSON."""
    payload = {
        "version": artifact.version,
        "source_path": artifact.source_path,
        "source_sha256": artifact.source_sha256,
        "flags": artifact.flags,
        "defines_modules": list(artifact.defines_modules),
        "uses_modules": list(artifact.uses_modules),
        "defines_procs": list(artifact.defines_procs),
        "defines_commons": list(artifact.defines_commons),
        "referenced_procs": list(artifact.referenced_procs),
        "is_block_data": artifact.is_block_data,
        "has_program": artifact.has_program,
        "header_rel_path": artifact.header_rel_path,
        "artifact_stage": artifact.artifact_stage,
        "program": source_checkpoint_to_data(artifact.program),
    }
    encoded = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    raw = _F2CMOD_MAGIC + zlib.compress(encoded, level=1)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(raw)
        os.replace(tmp_path, path)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def read_f2cmod(path: Path) -> F2cModArtifact:
    """Read and decompress an ``F2cModArtifact`` from *path*."""
    raw = path.read_bytes()
    if not raw.startswith(_F2CMOD_MAGIC):
        raise ValueError(f"Unsupported .f2cmod header in {path} (expected version {F2CMOD_VERSION})")
    decomp = zlib.decompressobj()
    data = decomp.decompress(raw[len(_F2CMOD_MAGIC):], _MAX_F2CMOD_UNCOMPRESSED_BYTES)
    if decomp.unconsumed_tail:
        raise ValueError(f".f2cmod payload exceeds {_MAX_F2CMOD_UNCOMPRESSED_BYTES} bytes limit in {path}")
    data += decomp.flush()
    if len(data) > _MAX_F2CMOD_UNCOMPRESSED_BYTES:
        raise ValueError(f".f2cmod payload exceeds {_MAX_F2CMOD_UNCOMPRESSED_BYTES} bytes limit in {path}")
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict) or payload.get("version") != F2CMOD_VERSION:
        raise ValueError(f"Unsupported .f2cmod payload in {path} (expected version {F2CMOD_VERSION})")
    prog_data = payload.get("program")
    if not isinstance(prog_data, dict):
        raise ValueError(f"Malformed .f2cmod program payload in {path}")
    program = source_checkpoint_from_data(prog_data, SourceProgram)
    return F2cModArtifact(
        source_path=str(payload["source_path"]),
        source_sha256=str(payload["source_sha256"]),
        flags=dict(payload.get("flags", {})),
        defines_modules=tuple(str(x) for x in payload.get("defines_modules", ())),
        uses_modules=tuple(str(x) for x in payload.get("uses_modules", ())),
        defines_procs=tuple(str(x) for x in payload.get("defines_procs", ())),
        defines_commons=tuple(str(x) for x in payload.get("defines_commons", ())),
        is_block_data=bool(payload.get("is_block_data", False)),
        has_program=bool(payload.get("has_program", False)),
        program=program,
        referenced_procs=tuple(str(x) for x in payload.get("referenced_procs", ())),
        header_rel_path=str(payload.get("header_rel_path", "")),
        artifact_stage=str(payload.get("artifact_stage", "syntax_snapshot")),
        version=F2CMOD_VERSION,
    )


@dataclass(frozen=True, slots=True)
class F2cModIndex:
    """Directory-wide index mapping modules, procs, and COMMON blocks to ``.f2cmod`` files."""

    modules: dict[str, str]
    procs: dict[str, list[str]]
    commons: dict[str, list[str]]
    session_has_program: bool
    files: dict[str, dict[str, Any]]

    def resolve_dependencies(
        self,
        uses: set[str],
        common_names: set[str],
        referenced_names: set[str],
        exclude_paths: set[str],
    ) -> list[str]:
        """Return ordered relative ``.f2cmod`` paths needed by a consumer batch."""
        needed: list[str] = []
        seen: set[str] = set()
        norm_excludes = {str(Path(p)) for p in exclude_paths}
        queue: deque[str] = deque()

        def _enqueue(rel: str) -> None:
            if rel in seen:
                return
            meta = self.files.get(rel, {})
            if meta.get("source_path") and str(Path(meta["source_path"])) in norm_excludes:
                return
            seen.add(rel)
            needed.append(rel)
            queue.append(rel)

        del common_names
        for mod in sorted(uses):
            rel = self.modules.get(mod.lower())
            if rel is not None:
                _enqueue(rel)
        for rname in sorted(referenced_names):
            for rel in self.procs.get(rname.lower(), ()):
                _enqueue(rel)

        while queue:
            cur_rel = queue.popleft()
            meta = self.files.get(cur_rel, {})
            for dep_mod in meta.get("uses_modules", ()):
                dep_rel = self.modules.get(dep_mod.lower())
                if dep_rel is not None:
                    _enqueue(dep_rel)

        return needed


def write_f2cmod_index(
    dir_path: Path,
    entries: Sequence[tuple[str, F2cModArtifact]],
) -> Path:
    """Write ``f2cmod_index.json`` inside *dir_path* from ``(rel_path, artifact)`` pairs."""
    meta_entries: list[tuple[str, dict[str, Any]]] = []
    for rel_path, art in entries:
        meta_entries.append((
            rel_path,
            {
                "source_path": art.source_path,
                "source_sha256": art.source_sha256,
                "defines_modules": list(art.defines_modules),
                "uses_modules": list(art.uses_modules),
                "defines_procs": list(art.defines_procs),
                "defines_commons": list(art.defines_commons),
                "referenced_procs": list(art.referenced_procs),
                "is_block_data": art.is_block_data,
                "has_program": art.has_program,
            },
        ))
    return write_f2cmod_index_from_metadata(dir_path, meta_entries)


def write_f2cmod_index_from_metadata(
    dir_path: Path,
    entries: Sequence[tuple[str, dict[str, Any]]],
) -> Path:
    """Write ``f2cmod_index.json`` inside *dir_path* from ``(rel_path, metadata_dict)`` pairs."""
    modules: dict[str, str] = {}
    procs: dict[str, list[str]] = {}
    commons: dict[str, list[str]] = {}
    files: dict[str, dict[str, Any]] = {}
    session_has_program = False

    for rel_path, meta in entries:
        has_prog = bool(meta.get("has_program", False))
        session_has_program = session_has_program or has_prog
        for m in meta.get("defines_modules", ()):
            modules.setdefault(m, rel_path)
        for pr in meta.get("defines_procs", ()):
            procs.setdefault(pr, [])
            if rel_path not in procs[pr]:
                procs[pr].append(rel_path)
        for cm in meta.get("defines_commons", ()):
            commons.setdefault(cm, [])
            if rel_path not in commons[cm]:
                commons[cm].append(rel_path)
        files[rel_path] = {
            "source_path": meta.get("source_path", ""),
            "source_sha256": meta.get("source_sha256", ""),
            "defines_modules": list(meta.get("defines_modules", ())),
            "uses_modules": list(meta.get("uses_modules", ())),
            "defines_procs": list(meta.get("defines_procs", ())),
            "defines_commons": list(meta.get("defines_commons", ())),
            "referenced_procs": list(meta.get("referenced_procs", ())),
            "is_block_data": bool(meta.get("is_block_data", False)),
            "has_program": has_prog,
        }

    index_path = dir_path / "f2cmod_index.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(
        json.dumps(
            {
                "f2cmod_version": F2CMOD_VERSION,
                "modules": modules,
                "procs": procs,
                "commons": commons,
                "session_has_program": session_has_program,
                "files": files,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return index_path


def read_f2cmod_index(dir_path: Path) -> F2cModIndex:
    """Load ``f2cmod_index.json`` from *dir_path*."""
    index_path = dir_path / "f2cmod_index.json"
    data = json.loads(index_path.read_text(encoding="utf-8"))
    ver = data.get("f2cmod_version")
    if ver != F2CMOD_VERSION:
        raise ValueError(f"Unsupported f2cmod_index version {ver!r} in {index_path}")
    return F2cModIndex(
        modules=dict(data.get("modules", {})),
        procs={k: list(v) for k, v in data.get("procs", {}).items()},
        commons={k: list(v) for k, v in data.get("commons", {}).items()},
        session_has_program=bool(data.get("session_has_program", False)),
        files=dict(data.get("files", {})),
    )
