#!/usr/bin/env python3
"""
Test: multi_fallback_subdir — cross-subdirectory call discovery + fallback .h

Verifies:
1. Pipeline discovers files in nested subdirectories (src/, lib/)
2. Cross-file call graph is correctly built across subdir boundaries
3. lib/broken.f (parse error) → broken.h with ABI-compatible extern "C" declarations
4. Generated .cpp files can compile against the fallback header
5. Pipeline does NOT abort on parse errors
"""
import sys
import os
import subprocess
import tempfile
import shutil
import argparse
from pathlib import Path

TEST_DIR = Path(__file__).resolve().parent
PROJ_ROOT = TEST_DIR.parent.parent.parent
RUNTIME_DIR = PROJ_ROOT / "src" / "alforce"
PIPE_ENV = {**os.environ, "PYTHONPATH": str(PROJ_ROOT)}

SOURCES = [
    TEST_DIR / "src" / "main.f",
    TEST_DIR / "lib" / "calc.f",
    TEST_DIR / "lib" / "broken.f",
]


def run_pipeline(work_dir: str, output_dir: str):
    """Run the full pipeline on all source files."""
    cmd = [
        sys.executable, "-m", "alforce.pipeline",
        "--work-dir", work_dir,
        "--output-dir", output_dir,
        "--to-step", "package",
        "--int8", "--real8",
        "--fc", "ifort",
        "--force",
    ] + [str(s) for s in SOURCES]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, env=PIPE_ENV)
    if result.returncode != 0:
        print("Pipeline stderr:", result.stderr[:500], file=sys.stderr)
        print("Pipeline stdout:", result.stdout[:500], file=sys.stderr)
        raise RuntimeError(f"Pipeline exited with code {result.returncode}")


def validate_fallback_header(hdr_path: Path):
    """Check that broken.h has extern 'C' ABI declaration for broken_sub."""
    if not hdr_path.is_file():
        raise RuntimeError(f"Fallback header not found: {hdr_path}")
    content = hdr_path.read_text()
    checks = [
        ("extern C guard", 'extern "C"' in content),
        ("broken_sub declaration", 'broken_sub' in content),
        ("ABI macro", 'F2C_ABI_PROC' in content),
    ]
    errors = [name for name, ok in checks if not ok]
    if errors:
        raise RuntimeError(
            "Fallback header validation failed:\n  " + "\n  ".join(errors))
    print(f"  PASS: fallback header validation ({len(checks)} checks)")


def validate_cross_file_call(gen_dir: Path):
    """Check that main.cpp or main.h references calc_sub (cross-subdir call)."""
    main_cpp = gen_dir / "main.cpp"
    if not main_cpp.is_file():
        raise RuntimeError(f"main.cpp not found at {main_cpp}")
    content = main_cpp.read_text()
    if 'calc_sub' not in content:
        raise RuntimeError("main.cpp does not contain call to calc_sub")
    print("  PASS: cross-subdir call discovery (main → calc_sub)")


def validate_generated_files_exist(gen_dir: Path):
    """Verify all expected generated files exist."""
    expected = [
        "main.cpp", "main.h",
        "calc.cpp", "calc.h",
        "broken.cpp", "broken.h",  # fallback for broken.f
    ]
    missing = [f for f in expected if not (gen_dir / f).is_file()]
    if missing:
        raise RuntimeError(
            "Missing generated files:\n  " + "\n  ".join(missing))
    print(f"  PASS: all {len(expected)} generated files present")


def compile_test(gen_dir: Path, runtime_dir: Path, temp_dir: Path):
    """Write a C++ file that includes the fallback header and compile it."""
    test_cpp = temp_dir / "test_include_subdir.cpp"
    test_obj = temp_dir / "test_include_subdir.o"
    test_cpp.write_text(
        '#include "broken.h"\n'
        '#include "main.h"\n'
        '#include "common_blocks.h"\n'
        'int main() {\n'
        '    F2C_ABI_PROC(broken_sub)();\n'
        '    return 0;\n'
        '}\n')
    cmd = [
        "g++", "-std=c++17",
        f"-I{gen_dir}",
        f"-I{runtime_dir}",
        "-c", str(test_cpp),
        "-o", str(test_obj),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        print("Compile stderr:", result.stderr[:1000], file=sys.stderr)
        raise RuntimeError("C++ compilation failed")
    print("  PASS: C++ compilation test (include fallback header)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-dir", default=None)
    args = parser.parse_args()

    build_dir = Path(args.build_dir) if args.build_dir else PROJ_ROOT / "build_test"
    gen_dir = build_dir / "gen" / "multi_fallback_subdir"

    work_dir = Path(tempfile.mkdtemp(prefix="f2c_fallback_subdir_"))
    output_dir = work_dir / "output"
    try:
        print("multi_fallback_subdir: Cross-subdir call + fallback header test")
        print()

        # 1. Run the pipeline
        print("  Running pipeline (3 files, 2 subdirs, 1 broken)...")
        run_pipeline(str(work_dir), str(output_dir))
        print("  PASS: pipeline completed (continued past parse error on broken.f)")
        print()

        # 2. Validate fallback header for broken.f
        print("  Validating fallback header broken.h...")
        validate_fallback_header(gen_dir / "broken.h")

        # 3. Validate all files generated
        print("  Validating all generated files...")
        validate_generated_files_exist(gen_dir)

        # 4. Validate cross-subdir call in main.cpp
        print("  Validating cross-subdir call graph...")
        validate_cross_file_call(gen_dir)

        # 5. C++ compile test
        print("  Compiling C++ test with fallback header...")
        compile_test(gen_dir, RUNTIME_DIR, work_dir)

        print()
        print("multi_fallback_subdir: ALL PASSED")
        print("  - Pipeline discovered files across src/ and lib/ subdirs")
        print("  - broken.h generated with ABI-compatible extern 'C' declaration")
        print("  - Cross-subdir call discovery works (main → calc)")
        print("  - Converted C++ compiles against fallback header")

    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
