# Multi-file test: multi_fallback_subdir
# Tests cross-subdirectory call discovery, INCLUDE path resolution,
# and fallback .h generation for unparseable files.
#
# Structure:
#   src/main.f   — PROGRAM, calls calc_sub() [from lib/calc.f]
#   lib/calc.f   — subroutine, parseable
#   lib/broken.f — subroutine, DELIBERATE PARSE ERROR, fallback .h expected
#
# The Fortran reference only builds main.f + calc.f (broken.f excluded).
# The pipeline processes ALL files and generates a fallback broken.h
# with ABI-compatible extern "C" declarations.

set(FORT_SRCS src/main.f lib/calc.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_fallback_subdir")

# ── Project root ──────────────────────────────────────────────
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable (reference, no broken.f) ────────────
add_executable(f2c_multi_fallback_subdir_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_fallback_subdir_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
add_dependencies(all_fortran f2c_multi_fallback_subdir_${FC_COMPILER})

# ── 2) C++ placeholder (real validation in test script) ──────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_multi_fallback_subdir_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_multi_fallback_subdir_cpp"
    COMMENT "multi_fallback_subdir: C++ placeholder")
add_custom_target(f2c_multi_fallback_subdir_cpp
    DEPENDS "${GEN_DIR}/f2c_multi_fallback_subdir_cpp")
add_dependencies(all_cpp f2c_multi_fallback_subdir_cpp)

# ── 3) Convert target (pipeline runs on ALL 3 files) ─────────
# All source files including broken.f are processed by the pipeline.
include(../../cmake/alforce_test.cmake)
alforce_add_convert(multi_fallback_subdir src/main.f lib/calc.f lib/broken.f)

# ── 4) CTest — fallback header validation (standalone Python) ─
add_test(NAME "multi_fallback_subdir"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_fallback_subdir.py"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("multi_fallback_subdir" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
