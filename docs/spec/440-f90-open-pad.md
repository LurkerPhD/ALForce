# f90_open_pad: Fix Fortran output caching by setting CWD in run.py

## Problem

The `f90_open_pad` test uses a relative path to its input file
(`../input_file_sample/input.txt`). When `run.py --run fort` cached the
Fortran output, it ran the binary from the project root CWD, where the
relative path didn't resolve correctly. The cache file was saved as
empty (0 bytes), causing every subsequent test run to report DIFF
(empty Fortran output vs correct C++ output).

## Root Cause

`run.py` used `subprocess.run([str(exe)], ...)` without a `cwd` argument.
The Fortran binary inherited `run.py`'s CWD (`/home/lurker/playground/deepf2c`),
where `../input_file_sample/input.txt` resolved to a non-existent path.

CTest ran the diff comparison from `build_test/` (set via
`WORKING_DIRECTORY` in CMakeLists.txt), where the relative path resolved
correctly. But since `cached=1`, the diff script read the empty cached
output instead of running the Fortran binary.

## Fix

Added `cwd=BUILD_DIR` to the `subprocess.run()` call in `run.py --run fort`,
matching the CWD that CTest uses when running tests.

## Files Changed

- `run.py`: Added `cwd=BUILD_DIR` to Fortran binary subprocess call.
