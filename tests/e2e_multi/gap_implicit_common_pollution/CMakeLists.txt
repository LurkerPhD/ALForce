# gap_implicit_common_pollution — implicit scalar vs cross-file COMMON member
# Source: benchmarks/NASTRAN-95/source/mis/adr.f (implicit scalar I) +
#         benchmarks/NASTRAN-95/source/mis/ifp.f (COMMON /IFPDTA/ I(100))
# Prod cycle: mis/adr  Failure: BUILD_FAIL
#
# Root cause: lookup()/get() on the scoped symbol table fall back to the
# GLOBAL scope, which holds cross-unit COMMON members.  victim.f's implicit
# scalar I collides with polluter.f's COMMON /PCM/ I(100), so victim.cpp
# declares arr<f2c_integer> i(100) — a g++ compile error.
#
# Convert-only test: run the pipeline on polluter.f + victim.f, then
# check_implicit_scalar.py asserts victim.cpp declares scalar i.

include(../../cmake/alforce_test.cmake)

alforce_add_convert(gap_implicit_common_pollution polluter.f victim.f)

# ── CTest - verify the implicit scalar stays scalar ──
add_test(NAME "gap_implicit_common_pollution"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/check_implicit_scalar.py"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("gap_implicit_common_pollution" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
