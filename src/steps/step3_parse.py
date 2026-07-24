#!/usr/bin/env python3
"""
Step 3: PARSE — Fortran lexical analysis and parsing.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from src.pipeline_utils import read_json, write_json, setup_logging
from src.lexer.lexer import FortranLexer, tokenize
from src.parser.parser import FortranParser, ParseError
from src.ast_nodes import (
    Program, Subroutine, Function, BlockData, Module, InterfaceBlock,
    Declaration, Assignment, Call, IfBlock, DoLoop,
    Goto, Return, Stop, IoStatement, Format,
    Literal, Identifier, ArrayRef, FunctionCall,
    BinaryOp, UnaryOp, MemberAccess, TypeDeclaration, TypeMember,
    StructureDeclaration,
)


def ast_to_dict(node) -> dict:
    """Convert an AST node to a JSON-serializable dict."""
    if node is None:
        return None

    if isinstance(node, (list, tuple)):
        return [ast_to_dict(n) for n in node]

    if not hasattr(node, "__dict__") and not isinstance(node, dict):
        return node

    result = {}

    # Handle dataclass nodes
    if hasattr(node, "__dataclass_fields__"):
        # Use __type__ if set in __dict__ (e.g. PAUSE), else use class name
        result["__type__"] = node.__dict__.get("__type__", type(node).__name__)
        for field_name in node.__dataclass_fields__:
            value = getattr(node, field_name)
            # Serialize node_type as integer value
            if field_name == "node_type":
                if value is not None:
                    result["node_type"] = value.value if hasattr(value, 'value') else value
                continue
            if isinstance(value, (list, tuple)):
                result[field_name] = [ast_to_dict(v) for v in value]
            elif hasattr(value, "__dataclass_fields__"):
                result[field_name] = ast_to_dict(value)
            elif isinstance(value, dict):
                result[field_name] = ast_to_dict(value)
            else:
                result[field_name] = value
        # Also serialize any dynamic attributes set at runtime on plain ASTNode
        # (e.g. loop_name on EXIT/CYCLE nodes), which are in __dict__ but not
        # declared as dataclass fields.
        for key, value in node.__dict__.items():
            if key in node.__dataclass_fields__ or key in result:
                continue
            if key == "node_type":
                continue
            if isinstance(value, (list, tuple)):
                result[key] = [ast_to_dict(v) for v in value]
            elif hasattr(value, "__dataclass_fields__") or hasattr(value, "__dict__"):
                result[key] = ast_to_dict(value)
            else:
                result[key] = value

    # Handle plain ASTNode or other objects with __dict__
    elif hasattr(node, "__dict__"):
        for key, value in node.__dict__.items():
            if key == "node_type":
                result["node_type"] = value.value if hasattr(value, 'value') else value
            elif isinstance(value, (list, tuple)):
                result[key] = [ast_to_dict(v) for v in value]
            elif hasattr(value, "__dataclass_fields__") or hasattr(value, "__dict__"):
                result[key] = ast_to_dict(value)
            else:
                result[key] = value

    elif isinstance(node, dict):
        # Recursively process dict values to handle nested AST nodes
        return {k: ast_to_dict(v) for k, v in node.items()}

    return result


def parse_file(file_text: str, source_file: str, free_format: bool) -> dict:
    """Parse a single Fortran file and return AST as dict."""
    # Tokenize
    lexer = FortranLexer(file_text, source_file, free_format)
    tokens = lexer.tokenize()

    # Create diagnostics collector for this file
    from src.diagnostics import DiagnosticCollector
    dc = DiagnosticCollector()

    # Parse
    parser = FortranParser(tokens, source_file, diagnostics=dc)
    units = parser.parse()
    errors = parser.errors if hasattr(parser, 'errors') else []

    # Collect parser diagnostics
    parse_diags = dc.to_json()

    # Convert to dict
    units_dict = [ast_to_dict(u) for u in units]

    result_errors = [str(e) for e in errors]
    result_status = "error" if not units_dict and errors else "ok"

    return {
        "status": "ok",
        "tokens": [{"kind": t.kind.name, "value": t.value, "line": t.line, "col": t.col}
                    for t in tokens],
        "units": units_dict,
        "errors": result_errors,
        "diagnostics": parse_diags,
        "warnings": [],
        "status": result_status,
    }


def run_parse(work_dir: str, force: bool = False) -> dict:
    """Parse all preprocessed files and return parse_result dict.

    Also writes parse.json to work_dir for caching/debugging.
    """
    setup_logging(work_dir, "step3_parse")

    preproc = read_json(work_dir, "preproc.json")

    parse_result = {
        "step": "parse",
        "files": [],
    }

    for finfo in preproc["files"]:
        file_id = finfo["id"]
        source_path = finfo["source_path"]
        text = finfo["preprocessed_text"]

        fmt = finfo.get("format", "")
        if fmt == "fixed":
            is_free = False
        elif fmt == "free":
            is_free = True
        else:
            is_free = source_path.endswith((".f90", ".F90", ".f95", ".F95", ".f03", ".F03", ".f08", ".F08"))

        result = parse_file(text, source_path, is_free)
        result["id"] = file_id
        result["source_path"] = source_path
        parse_result["files"].append(result)

        status = "OK" if result["status"] == "ok" else "FAIL"
        print(f"  [{status}] {source_path}")

    write_json(work_dir, "parse.json", parse_result)

    ok_count = sum(1 for f in parse_result["files"] if f["status"] == "ok")
    fail_count = len(parse_result["files"]) - ok_count
    print(f"Parsed {ok_count}/{len(parse_result['files'])} file(s) successfully")

    return parse_result


def main():
    parser = argparse.ArgumentParser(description="Step 3: Parse Fortran files")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()
    run_parse(args.work_dir, args.force)


if __name__ == "__main__":
    main()


if __name__ == "__main__":
    main()
