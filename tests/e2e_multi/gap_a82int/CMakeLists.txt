# gap_a82int - cross-file #include must carry the deep subdirectory
# Source: benchmarks/NASTRAN-95/source/mis/a82int.f  (CALL NA12IF)
# Prod cycle: mis/a82int  Failure: BUILD_FAIL
#
# Root cause: CrossFileIncludePass emits the callee header as a bare stem
# (#include "na12if.h") even when the callee lives in a subdirectory.  In
# the incremental NASTRAN build only PASS+WIP headers are placed in the
# build dir, so an unconverted callee's header is reachable only through
# the -I<cpp_candidates> search path.  The include must be subdir-qualified:
#     #include "deep/na12if.h"
#
# Convert-only test: run the pipeline on main.f + deep/na12if.f, then
# check_cross_file_include.py asserts the generated caller include path
# contains the deep/ directory.

include(../../cmake/alforce_test.cmake)

alforce_add_convert(gap_a82int main.f deep/na12if.f)

# ── CTest - verify the cross-file include carries the deep subdir ──
add_test(NAME "gap_a82int"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/check_cross_file_include.py"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("gap_a82int" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
