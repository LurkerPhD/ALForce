# Multi-file test: gap_bindc_c_name_definition
# A top-level BIND(C) procedure DEFINITION with BIND(C, NAME="c_add_c") must
# define the exact C symbol `c_add_c` (the NAME=), not the Fortran identifier
# `c_add`.  A plain C caller links the NAME=.
#
#   c_impl.f90 — a top-level subroutine `c_add` bound to C name `c_add_c`
#   main.c     — C caller invoking `c_add_c`
#   test_bindc_name.py — runs the pipeline, builds the Fortran reference and
#                        the generated C++ (each linked with main.c), checks
#                        the emitted symbol with nm, and compares output.
#
# The Fortran reference executable builds normally (gfortran).  The C++ side
# is validated by test_bindc_name.py because the standard diff harness cannot
# link a hand-written C caller into the generated .cpp.

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_bindc_c_name_definition")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran reference executable (gfortran + C caller) ─────
add_executable(f2c_gap_bindc_c_name_definition_${FC_COMPILER}
    c_impl.f90
    ${CMAKE_CURRENT_SOURCE_DIR}/main.c)
set_target_properties(f2c_gap_bindc_c_name_definition_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE C)
add_dependencies(all_fortran f2c_gap_bindc_c_name_definition_${FC_COMPILER})

# ── 2) C++ placeholder (real validation in test_bindc_name.py) ─────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_bindc_c_name_definition_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_bindc_c_name_definition_cpp"
    COMMENT "gap_bindc_c_name_definition: C++ placeholder (validated by test_bindc_name.py)")
add_custom_target(f2c_gap_bindc_c_name_definition_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_bindc_c_name_definition_cpp")
add_dependencies(all_cpp f2c_gap_bindc_c_name_definition_cpp)

# ── 3) Convert target (pipeline runs on the .f90) ─────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_bindc_c_name_definition c_impl.f90)

# ── 4) CTest — scripted validation ────────────────────────────
add_test(NAME "gap_bindc_c_name_definition"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_bindc_name.py"
        --name "gap_bindc_c_name_definition"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("gap_bindc_c_name_definition" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
