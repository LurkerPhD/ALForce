# Multi-file test: gap_bindc_c_abi_params
# A top-level BIND(C) procedure DEFINITION's parameters must be emitted with
# the C ABI shape the C declaration gives them — a plain pointer to the
# mapped element type, and `char*` (with no hidden length) for
# `character(kind=c_char)`.  A plain C caller links against that declaration.
#
#   c_impl.f90 — a BIND(C) subroutine taking a c_char scalar, a fixed-size
#                c_char array, a real(c_double) array and a VALUE scalar
#   main.c     — C caller declaring those parameters with the C types
#   test_bindc_abi_params.py — runs the pipeline, checks the emitted
#                signature, builds the Fortran reference and the generated
#                C++ (each linked with main.c), and compares output.
#
# The Fortran reference executable builds normally (gfortran).  The C++ side
# is validated by test_bindc_abi_params.py because the standard diff harness
# cannot link a hand-written C caller into the generated .cpp.

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_bindc_c_abi_params")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran reference executable (gfortran + C caller) ─────
add_executable(f2c_gap_bindc_c_abi_params_${FC_COMPILER}
    c_impl.f90
    ${CMAKE_CURRENT_SOURCE_DIR}/main.c)
set_target_properties(f2c_gap_bindc_c_abi_params_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE C)
add_dependencies(all_fortran f2c_gap_bindc_c_abi_params_${FC_COMPILER})

# ── 2) C++ placeholder (real validation in test_bindc_abi_params.py) ─────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_bindc_c_abi_params_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_bindc_c_abi_params_cpp"
    COMMENT "gap_bindc_c_abi_params: C++ placeholder (validated by test_bindc_abi_params.py)")
add_custom_target(f2c_gap_bindc_c_abi_params_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_bindc_c_abi_params_cpp")
add_dependencies(all_cpp f2c_gap_bindc_c_abi_params_cpp)

# ── 3) Convert target (pipeline runs on the .f90) ─────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_bindc_c_abi_params c_impl.f90)

# ── 4) CTest — scripted validation ────────────────────────────
add_test(NAME "gap_bindc_c_abi_params"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_bindc_abi_params.py"
        --name "gap_bindc_c_abi_params"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("gap_bindc_c_abi_params" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
