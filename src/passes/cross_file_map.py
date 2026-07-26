"""
CrossFileMapPass — Build function → defining file mapping for cross-file includes.

Populates:
  - ``ctx.func_def_file``  — {func_name_lower: file_id}
  - ``ctx.file_id_to_header`` — {file_id: "stem.h"}
"""

from __future__ import annotations
import os
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult


class CrossFileMapPass(Pass):
    """Build function → file mapping for cross-file references."""

    name = "cross-file-map"
    description = "Build function → file mapping for cross-file references"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"func_def_file", "file_id_to_header"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        func_def_file: Dict[str, str] = {}
        file_id_to_header: Dict[str, str] = {}

        files = input_data.get("files", [])
        for finfo in files:
            fid = finfo.get("id", "")
            src_path = finfo.get("source_path", "")
            base = os.path.splitext(os.path.basename(src_path))[0]
            file_id_to_header[fid] = f"{base}.h"

            for unit in finfo.get("units", []):
                utype = unit.get("__type__", "")
                uname = unit.get("name", "")
                if utype in ("Program", "Subroutine", "Function", "Module") and uname:
                    func_def_file[uname.lower()] = fid
                for entry in unit.get("entries", []):
                    ename = entry.get("name", "").lower()
                    if ename:
                        func_def_file[ename] = fid
                for contained in unit.get("contains", []):
                    cname = contained.get("name", "").lower()
                    if cname:
                        func_def_file[cname] = fid

        ctx.func_def_file = func_def_file
        ctx.file_id_to_header = file_id_to_header
        return PassResult.success(input_data)
