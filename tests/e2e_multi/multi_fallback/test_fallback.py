#!/usr/bin/env python3
"""
Test: T2 fallback header — an unconvertible .f file still produces
a .h that can be included by C++ code.

Verifies:
1. Pipeline runs to completion (step3 doesn't abort on parse error)
2. bad.h is generated with extern "C" declarations for write_msg
3. A C++ compilation unit including bad.h compiles successfully
"""
import sys
import os
import subprocess
import tempfile
import shutil

TEST_DIR = os.path.dirname(os.path.abspath(__file__))
PROJ_ROOT = os.path.normpath(os.path.join(TEST_DIR, "..", "..", ".."))
SRC_DIR = os.path.join(PROJ_ROOT, "src")
RUNTIME_DIR = os.path.join(SRC_DIR, "alforce")
_EXISTING_PP = os.environ.get("PYTHONPATH", "")
PIPE_ENV = {
    **os.environ,
    "PYTHONPATH": f"{SRC_DIR}{os.pathsep}{_EXISTING_PP}" if _EXISTING_PP else SRC_DIR,
}

SOURCES = [
    os.path.join(TEST_DIR, "good.f"),
    os.path.join(TEST_DIR, "bad.f"),
]


def run_pipeline(work_dir: str, output_dir: str):
    """Run the full pipeline on both source files."""
    cmd = [
        sys.executable, "-m", "alforce.pipeline",
        "--work-dir", work_dir,
        "--output-dir", output_dir,
        "--to-step", "package",
        "--int8", "--real8",
        "--fc", "ifort",
        "--force",
    ] + SOURCES
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=PIPE_ENV)
    if result.returncode != 0:
        print("Pipeline stderr:", result.stderr[:500], file=sys.stderr)
        print("Pipeline stdout:", result.stdout[:500], file=sys.stderr)
        raise RuntimeError(f"Pipeline exited with code {result.returncode}")


def validate_header(hdr_path: str):
    """Check that bad.h has extern 'C' declaration for write_msg."""
    if not os.path.isfile(hdr_path):
        raise RuntimeError(f"Header not found: {hdr_path}")
    content = open(hdr_path).read()
    checks = [
        ("extern C guard", 'extern "C"' in content),
        ("write_msg declaration", 'write_msg' in content),
        ("ABI macro", 'F2C_ABI_PROC' in content),
    ]
    errors = []
    for name, ok in checks:
        if not ok:
            errors.append(f"Missing: {name}")
    if errors:
        raise RuntimeError("Header validation failed:\n  " + "\n  ".join(errors))
    print(f"  PASS: header validation ({len(checks)} checks)")


def compile_test(hdr_path: str, runtime_dir: str, temp_dir: str):
    """Write a minimal C++ file that includes the fallback header and compile it."""
    test_cpp = os.path.join(temp_dir, "test_include.cpp")
    test_obj = os.path.join(temp_dir, "test_include.o")
    # Include the generated header
    gen_dir = os.path.dirname(hdr_path)
    header_name = os.path.basename(hdr_path)
    with open(test_cpp, "w") as f:
        f.write(f'#include "{header_name}"\n')
        f.write('int main() {\n')
        f.write('    // Just verify the header compiles\n')
        f.write('    F2C_ABI_PROC(write_msg)();\n')
        f.write('    return 0;\n')
        f.write('}\n')
    # Compile
    cmd = [
        "g++", "-std=c++17",
        f"-I{gen_dir}",
        f"-I{runtime_dir}",
        "-c", test_cpp,
        "-o", test_obj,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        print("Compile stderr:", result.stderr[:1000], file=sys.stderr)
        raise RuntimeError("C++ compilation failed")
    print("  PASS: C++ compilation of header include")


def main():
    work_dir = tempfile.mkdtemp(prefix="f2c_fallback_test_")
    output_dir = os.path.join(work_dir, "output")
    try:
        print("T2: Fallback header test")
        print()

        # 1. Run the pipeline
        print("  Running pipeline (expecting parse error on bad.f)...")
        run_pipeline(work_dir, output_dir)
        print("  PASS: pipeline completed (step3 continued on parse error)")

        # 2. Validate the generated header
        hdr_path = os.path.join(output_dir, "bad.h")
        print(f"  Checking {hdr_path}...")
        validate_header(hdr_path)

        # 3. Compile a C++ file that includes the header
        print("  Compiling C++ include test...")
        compile_test(hdr_path, RUNTIME_DIR, work_dir)

        print()
        print("PASS: all fallback header checks passed")

    except Exception as e:
        print(f"\nFAIL: {e}", file=sys.stderr)
        sys.exit(1)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
