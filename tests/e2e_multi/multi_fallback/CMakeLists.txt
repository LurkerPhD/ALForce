# Multi-file fallback test: validates fallback header for unconvertible files.
# Tests that the pipeline continues past parse errors and generates
# headers that C++ code can include.
# NOTE: bad.f is intentionally unparseable — it will NOT compile with ifort.
# The real test is test_fallback.py which runs the pipeline and validates
# the generated headers.

set(FORT_SRCS good.f bad.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_fallback")

# ── 1) Fortran executable (good.f only; bad.f is intentionally broken) ──
add_executable(f2c_multi_fallback_${FC_COMPILER} good.f)
set_target_properties(f2c_multi_fallback_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
add_dependencies(all_fortran f2c_multi_fallback_${FC_COMPILER})

# ── 2) C++ placeholder for v2 runner compatibility ────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_multi_fallback_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_multi_fallback_cpp"
    COMMENT "multi_fallback: C++ placeholder")
add_custom_target(f2c_multi_fallback_cpp
    DEPENDS "${GEN_DIR}/f2c_multi_fallback_cpp")
add_dependencies(all_cpp f2c_multi_fallback_cpp)

# ── 3) CTest: fallback header validation (standalone Python test) ──────
add_test(NAME "multi_fallback"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_fallback.py")
set_tests_properties("multi_fallback" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
