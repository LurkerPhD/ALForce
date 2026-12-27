"""SourceProgram decoding and external module discovery pass (Phase 1 entry)."""

from __future__ import annotations

from collections import deque
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, List, Sequence, Set

from alforce.compile_commands import FileCompileFlags
from alforce.diagnostics import DiagnosticCollector
from alforce.hir.f2cmod import (
    build_f2cmod_artifact,
    is_f2cmod_fresh,
    read_f2cmod,
    read_f2cmod_index,
)
from alforce.parser.parser import ParseError
from alforce.parser.source_parse import parse_file_to_source_program
from alforce.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file


class FortranASTToHIRPass(Pass):
    """Decode authoritative SourceProgram payloads and discover external modules."""

    name = "ast-to-hir"
    description = "Decode SourceProgram and discover external module SourcePrograms"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {
        "source_program",
        "source_programs",
        "source_file_paths",
        "source_file_flag_ids",
        "source_flag_ids_by_path",
        "abi_target",
        "mixed_build",
        "external_module_file_ids",
        "f2cmod_file_headers",
        "_pending_f2cmods",
        "file_flags",
    }

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()

    def _discover_external_module_programs(
        self,
        decoded_programs: Sequence[Any],
        source_file_paths: Dict[Any, str],
        ctx: PassContext,
        ext_flag_ids_out: Dict[Any, str] | None = None,
        f2cmod_headers_out: Dict[Any, str] | None = None,
    ) -> tuple[list[Any], dict[Any, str], set[Any]]:
        """Discover and load external modules via ``.f2cmod`` or raw Fortran scan."""
        _INTRINSIC_MODS = frozenset({
            "iso_c_binding",
            "iso_fortran_env",
            "ieee_arithmetic",
            "ieee_exceptions",
            "ieee_features",
            "omp_lib",
        })
        _MOD_DEF_RE = re.compile(r"^\s*module\s+([a-zA-Z_]\w*)\b", re.IGNORECASE | re.MULTILINE)
        _FORTRAN_EXTS = frozenset({".f", ".for", ".ftn", ".f90", ".f95", ".f03", ".f08", ".F", ".F90", ".F95", ".F03", ".F08"})
        _SKIP_DIRS = frozenset({"CMakeFiles", "__pycache__", ".git", ".venv", "build", "modules", "ref", "cpp"})
        excluded_dir_names = ctx.module_scan_excluded_dirs

        defined_mods: set[str] = set()
        used_mods: set[str] = set()

        def _scalar_text(node: Any, fname: str) -> str:
            for fld in getattr(node, "fields", ()):
                if getattr(fld.name, "value", fld.name) == fname:
                    for it in fld.items:
                        val = getattr(it, "value", None)
                        if isinstance(val, str):
                            return val
            return ""

        def _collect_from_program(prog: Any) -> None:
            for nd in getattr(prog, "nodes", ()):
                sp: tuple[Any, ...] = getattr(nd.node_id, "structural_path", ())
                tag = str(sp[1]) if len(sp) > 1 else ""
                if tag == "Module":
                    mname = (_scalar_text(nd, "name") or _scalar_text(nd, "base_name")).strip().lower()
                    if mname:
                        defined_mods.add(mname)
                elif tag == "UseStmt":
                    uname = _scalar_text(nd, "module_name").strip().lower()
                    if uname:
                        used_mods.add(uname)

        for prog in decoded_programs:
            _collect_from_program(prog)

        converted_abs = {os.path.abspath(p) for p in source_file_paths.values() if p}
        loaded_ext_abs: set[str] = set()
        ext_programs: list[Any] = []
        ext_paths: dict[Any, str] = {}
        ext_fids: set[Any] = set()

        def _register_f2cmod(f2cmod_path: Path) -> bool:
            try:
                art = read_f2cmod(f2cmod_path)
            except (OSError, ValueError) as exc:
                self._dc.note("N004", f"Skipped .f2cmod {f2cmod_path}: {exc}")
                return False
            if not is_f2cmod_fresh(art):
                self._dc.note("N004", f"Skipped stale .f2cmod {f2cmod_path}: source changed on disk")
                return False
            art_abs = (
                os.path.abspath(art.source_path)
                if art.source_path
                else str(f2cmod_path.resolve())
            )
            if art_abs in converted_abs or art_abs in loaded_ext_abs:
                return False
            loaded_ext_abs.add(art_abs)
            ext_programs.append(art.program)
            flag_id = f"__f2cmod__:{art_abs}"
            if art.flags:
                ctx.file_flags[flag_id] = FileCompileFlags.from_dict(art.flags)
            for sf in art.program.files:
                ext_fids.add(sf.file_id)
                ext_paths[sf.file_id] = art.source_path or str(f2cmod_path)
                if ext_flag_ids_out is not None and art.flags:
                    ext_flag_ids_out.setdefault(sf.file_id, flag_id)
                if f2cmod_headers_out is not None:
                    f2cmod_headers_out[sf.file_id] = art.header_rel_path
            _collect_from_program(art.program)
            return True

        for pre_path in getattr(ctx, "preloaded_f2cmod_paths", ()) or ():
            if pre_path:
                _register_f2cmod(Path(pre_path))

        unresolved = [m for m in sorted(used_mods) if m not in defined_mods and m not in _INTRINSIC_MODS]
        if not unresolved:
            return ext_programs, ext_paths, ext_fids

        mod_dirs = [Path(d) for d in (getattr(ctx, "mod_dirs", ()) or ()) if d]
        f2cmod_index: dict[str, Path] = {}
        for mdir in mod_dirs:
            idx_path = mdir / "f2cmod_index.json"
            if idx_path.is_file():
                try:
                    idx = read_f2cmod_index(mdir)
                except (OSError, ValueError) as exc:
                    self._dc.note("N004", f"Skipped f2cmod_index {idx_path}: {exc}")
                    continue
                for mname, rel in idx.modules.items():
                    cand = Path(rel)
                    if not cand.is_absolute():
                        cand = mdir / cand
                    f2cmod_index.setdefault(mname.lower(), cand)

        def _find_f2cmod_for_module(mname: str) -> Path | None:
            cand = f2cmod_index.get(mname)
            if cand is not None and cand.is_file():
                return cand
            for mdir in mod_dirs:
                direct = mdir / f"{mname}.f2cmod"
                if direct.is_file():
                    return direct
            return None

        mod_candidates: dict[str, list[str]] | None = None
        manifest_map = {
            str(k).strip().lower(): os.path.abspath(str(v))
            for k, v in (ctx.external_module_manifest or {}).items()
            if k and v
        }
        prebuilt_mod_dirs: list[Path] = []
        seen_mod_dir_keys: set[str] = set()
        for mdir in mod_dirs:
            key = os.path.abspath(str(mdir))
            if key not in seen_mod_dir_keys:
                seen_mod_dir_keys.add(key)
                prebuilt_mod_dirs.append(mdir)
        for ff in (getattr(ctx, "file_flags", None) or {}).values():
            for raw_dir in (getattr(ff, "module_dir", ""), *(getattr(ff, "include_dirs", ()) or ())):
                if not raw_dir:
                    continue
                key = os.path.abspath(str(raw_dir))
                if key not in seen_mod_dir_keys:
                    seen_mod_dir_keys.add(key)
                    prebuilt_mod_dirs.append(Path(raw_dir))

        def _find_prebuilt_mod_for_module(mname: str) -> Path | None:
            for mdir in prebuilt_mod_dirs:
                direct = mdir / f"{mname}.mod"
                if direct.is_file():
                    return direct
            return None

        def _ensure_source_mod_index() -> dict[str, list[str]]:
            nonlocal mod_candidates
            if mod_candidates is not None:
                return mod_candidates
            mod_candidates = {}
            if not ctx.allow_heuristic_module_scan:
                return mod_candidates
            tier1_dirs = sorted({
                os.path.dirname(p)
                for p in converted_abs
                if os.path.isdir(os.path.dirname(p))
                and os.path.basename(os.path.dirname(p)) not in excluded_dir_names
            })
            if not tier1_dirs:
                return mod_candidates

            def _scan_roots(roots: Sequence[str]) -> None:
                assert mod_candidates is not None
                for root_dir in roots:
                    for dirpath, dirnames, filenames in os.walk(root_dir):
                        dirnames[:] = sorted(
                            d for d in dirnames
                            if not d.startswith(".") and not d.startswith("build") and d not in _SKIP_DIRS
                        )
                        for fname in sorted(filenames):
                            if Path(fname).suffix not in _FORTRAN_EXTS:
                                continue
                            fpath = os.path.abspath(os.path.join(dirpath, fname))
                            if fpath in converted_abs:
                                continue
                            try:
                                text = Path(fpath).read_text(encoding="utf-8", errors="replace")
                            except OSError:
                                continue
                            for m in _MOD_DEF_RE.finditer(text):
                                mname = m.group(1).lower()
                                if mname != "procedure":
                                    bucket = mod_candidates.setdefault(mname, [])
                                    if fpath not in bucket:
                                        bucket.append(fpath)

            _scan_roots(tier1_dirs)
            if any(m not in mod_candidates and m not in manifest_map for m in unresolved):
                home_dir = os.path.expanduser("~")
                tmp_dir = os.path.abspath(tempfile.gettempdir())
                tier2_dirs: list[str] = []
                for d in tier1_dirs:
                    parent = os.path.dirname(d)
                    if (
                        parent
                        and parent not in ("/", tmp_dir, home_dir)
                        and os.path.basename(parent) not in excluded_dir_names
                        and not os.path.exists(os.path.join(parent, ".git"))
                        and os.path.isdir(parent)
                    ):
                        tier2_dirs.append(parent)
                if tier2_dirs:
                    _scan_roots(sorted(set(tier2_dirs)))
            return mod_candidates

        queue: deque[str] = deque(unresolved)
        parsed_files: set[str] = set()
        loader = ctx.external_module_loader or parse_file_to_source_program

        def _register_external_program(ext_prog: Any, ext_path: str, abs_key: str) -> None:
            ext_programs.append(ext_prog)
            loaded_ext_abs.add(abs_key)
            for sf in ext_prog.files:
                ext_fids.add(sf.file_id)
                ext_paths[sf.file_id] = ext_path
            before_used = set(used_mods)
            _collect_from_program(ext_prog)
            for new_u in sorted(used_mods - before_used):
                if new_u not in defined_mods and new_u not in _INTRINSIC_MODS:
                    queue.append(new_u)

        def _can_resolve_external_module(dep_mod: str) -> bool:
            if dep_mod in defined_mods or dep_mod in _INTRINSIC_MODS:
                return True
            if _find_f2cmod_for_module(dep_mod) is not None:
                return True
            if dep_mod in manifest_map:
                return True
            if _find_prebuilt_mod_for_module(dep_mod) is not None:
                return True
            return dep_mod in _ensure_source_mod_index()

        while queue:
            mname = queue.popleft()
            if mname in defined_mods or mname in _INTRINSIC_MODS:
                continue
            f2cmod_cand = _find_f2cmod_for_module(mname)
            if f2cmod_cand is not None:
                before_used = set(used_mods)
                if _register_f2cmod(f2cmod_cand):
                    for new_u in sorted(used_mods - before_used):
                        if new_u not in defined_mods and new_u not in _INTRINSIC_MODS:
                            queue.append(new_u)
                continue

            fpath = manifest_map.get(mname, "")
            if not fpath:
                cands = _ensure_source_mod_index().get(mname, [])
                if len(cands) > 1:
                    self._dc.warning(
                        "W_MOD_AMBIG",
                        f"Multiple candidate files define module '{mname}': {', '.join(cands)}",
                    )
                fpath = cands[0] if cands else ""
            if fpath and fpath not in parsed_files and os.path.abspath(fpath) not in loaded_ext_abs:
                parsed_files.add(fpath)
                try:
                    ext_prog = loader(
                        fpath,
                        [os.path.dirname(fpath)],
                        ctx.fortran_compiler,
                    )
                except (OSError, ValueError, RuntimeError, ParseError) as exc:
                    self._dc.note("N004", f"Skipped external module {fpath}: {exc}")
                    continue
                if ext_prog is not None:
                    _register_external_program(ext_prog, fpath, os.path.abspath(fpath))
                continue

            mod_cand = _find_prebuilt_mod_for_module(mname)
            if mod_cand is None:
                continue
            mod_abs = os.path.abspath(str(mod_cand))
            if mod_abs in loaded_ext_abs:
                continue
            from alforce.abi.gfortran_mod import gfortran_mod_to_fortran_stub

            stub = gfortran_mod_to_fortran_stub(
                mod_cand,
                mname,
                can_resolve_module=_can_resolve_external_module,
                resolve_mod_path=_find_prebuilt_mod_for_module,
            )
            if stub is None:
                continue
            with tempfile.TemporaryDirectory(prefix="alforce-modstub-") as tmp_dir:
                stub_path = Path(tmp_dir) / f"{mname}.f90"
                stub_path.write_text(stub, encoding="utf-8")
                try:
                    ext_prog = loader(
                        str(stub_path),
                        [str(d) for d in prebuilt_mod_dirs],
                        ctx.fortran_compiler,
                    )
                except (OSError, ValueError, RuntimeError, ParseError) as exc:
                    self._dc.note("N004", f"Skipped prebuilt module {mod_cand}: {exc}")
                    continue
            if ext_prog is not None:
                _register_external_program(ext_prog, str(mod_cand), mod_abs)

        return ext_programs, ext_paths, ext_fids

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        from alforce.abi.target import AbiTarget
        from alforce.hir.source_program_builder import source_program_from_data

        decoded_programs: List[Any] = []
        source_file_paths: Dict[Any, str] = {}
        file_flag_ids: Dict[Any, str] = {}
        flag_ids_by_path: Dict[str, str] = {}

        decoded_meta: List[tuple[Any, str, str]] = []
        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            source_path = finfo.get("source_path", "")
            fid_str = finfo.get("id", "")
            if source_path and fid_str:
                flag_ids_by_path[source_path] = fid_str
            live_prog = ctx._live_source_programs.pop(fid_str, None) if fid_str else None
            if live_prog is not None:
                program = live_prog
            elif "source_program" in finfo:
                program = source_program_from_data(finfo["source_program"])
            else:
                self._dc.error(
                    "E013",
                    f"{source_path}: parser output is missing required SourceProgram payload",
                )
                continue
            ctx._prevalidated_source_programs.add(id(program))
            decoded_programs.append(program)
            decoded_meta.append((program, source_path, fid_str))
            for sf in program.files:
                source_file_paths[sf.file_id] = source_path or (
                    str(sf.file_id.key[0]) if sf.file_id.key else ""
                )
                if fid_str:
                    file_flag_ids.setdefault(sf.file_id, fid_str)

        ctx._pending_f2cmods = []
        if ctx.mod_out_dir and decoded_meta:
            for program, source_path, fid_str in decoded_meta:
                sha = ""
                if source_path and os.path.isfile(source_path):
                    try:
                        sha = hashlib.sha256(Path(source_path).read_bytes()).hexdigest()
                    except OSError:
                        sha = ""
                rel_dir = (
                    (ctx.generated_output_dirs or {}).get(Path(source_path).resolve(), "")
                    if source_path
                    else ""
                )
                header_rel = (
                    (Path(rel_dir) / f"{Path(source_path).stem}.h").as_posix()
                    if source_path
                    else ""
                )
                art = build_f2cmod_artifact(
                    source_path=source_path,
                    source_sha256=sha,
                    flags=flags_for_file(ctx, fid_str, source_path).as_dict(),
                    program=program,
                    header_rel_path=header_rel,
                    artifact_stage="syntax_snapshot",
                )
                for mname in art.defines_modules:
                    ctx._pending_f2cmods.append((mname, art))

        ext_f2cmod_headers: Dict[Any, str] = {}
        if decoded_programs:
            ext_flag_ids: Dict[Any, str] = {}
            ext_progs, ext_paths, ext_fids = self._discover_external_module_programs(
                decoded_programs,
                source_file_paths,
                ctx,
                ext_flag_ids_out=ext_flag_ids,
                f2cmod_headers_out=ext_f2cmod_headers,
            )
            if ext_progs:
                for ep in ext_progs:
                    ctx._prevalidated_source_programs.add(id(ep))
                decoded_programs = [*ext_progs, *decoded_programs]
                source_file_paths.update(ext_paths)
                file_flag_ids.update(ext_flag_ids)
                ctx.external_module_file_ids = frozenset(ext_fids)
            else:
                ctx.external_module_file_ids = frozenset()
        else:
            ctx.external_module_file_ids = frozenset()

        ctx.source_programs = decoded_programs
        ctx.source_program = decoded_programs[0] if decoded_programs else None
        ctx._live_source_programs.clear()
        ctx.source_file_paths = source_file_paths
        ctx.source_file_flag_ids = file_flag_ids
        ctx.source_flag_ids_by_path = flag_ids_by_path
        ctx.f2cmod_file_headers = ext_f2cmod_headers
        ctx.abi_target = AbiTarget(name_suffix=ctx.name_suffix)
        ctx.mixed_build = False
        if decoded_programs:
            self._dc.note(
                "N003",
                f"Decoded {len(decoded_programs)} authoritative SourceProgram(s)",
            )
        valid_paths = frozenset(source_file_paths.values())
        if self._dc.has_errors:
            return PassResult.failure(
                self._dc,
                partial_output=input_data,
                published_outputs=self.produces if decoded_programs else frozenset(),
                valid_files=valid_paths,
            )
        return PassResult.success(input_data, diagnostics=self._dc, valid_files=valid_paths)
