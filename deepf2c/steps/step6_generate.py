#!/usr/bin/env python3
"""
Step 6: GENERATE — C++ code generation.
"""
import sys, os, shutil
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import argparse
from pathlib import Path
from deepf2c.pipeline_utils import read_json, write_json, setup_logging
from deepf2c.codegen.generator import CppGenerator


def main():
    parser = argparse.ArgumentParser(description="Step 6: Generate C++ code")
    parser.add_argument("--work-dir", default=".f2c_work", help="Working directory")
    parser.add_argument("--output-dir", default="f2c_output", help="Output directory")
    parser.add_argument("--force", action="store_true", help="Force re-run")
    args = parser.parse_args()

    setup_logging(args.work_dir, "step6_generate")

    parse_result = read_json(args.work_dir, "parse.json")
    analyze_result = read_json(args.work_dir, "analyze.json")

    # Create output directory
    os.makedirs(args.output_dir, exist_ok=True)

    # Generate
    gen = CppGenerator()
    result = gen.generate(parse_result, analyze_result)

    # Write per-file outputs
    outputs = []
    for fout in result["files"]:
        cpp_path = os.path.join(args.output_dir, fout["file"])
        hdr_path = os.path.join(args.output_dir, fout["header"])

        with open(cpp_path, "w") as f:
            f.write(fout["cpp_source"])
        with open(hdr_path, "w") as f:
            f.write(fout["header_source"])

        outputs.append({
            "file": cpp_path,
            "size": len(fout["cpp_source"]),
        })
        outputs.append({
            "file": hdr_path,
            "size": len(fout["header_source"]),
        })

    # Write shared files
    for fname, content in result["shared"].items():
        fpath = os.path.join(args.output_dir, fname)
        with open(fpath, "w") as f:
            f.write(content)
        outputs.append({"file": fpath, "size": len(content)})

    # Copy runtime headers to output
    runtime_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "runtime")
    if os.path.isdir(runtime_dir):
        for fn in os.listdir(runtime_dir):
            if fn.endswith(".h"):
                src = os.path.join(runtime_dir, fn)
                dst = os.path.join(args.output_dir, fn)
                shutil.copy2(src, dst)
                outputs.append({"file": dst, "size": os.path.getsize(dst)})

    generate_result = {
        "step": "generate",
        "outputs": outputs,
        "total_output_size": sum(o["size"] for o in outputs),
    }

    write_json(args.work_dir, "generate.json", generate_result)
    print(f"Generated {len(outputs)} output file(s) in {args.output_dir}/")


if __name__ == "__main__":
    main()
