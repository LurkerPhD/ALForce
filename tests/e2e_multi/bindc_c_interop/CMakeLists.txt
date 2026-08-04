# Multi-file test: bindc_c_interop
# BIND(C) procedures must use the C calling convention so a plain C caller
# can link the generated symbol directly (no module mangling / underscore).
#
#   c_iface.f90 — module with a BIND(C) subroutine c_add
#   main.c      — C caller invoking c_add
#   test_bindc.py — runs the pipeline, builds Fortran ref + generated C++
#                   (each linked with main.c), and compares output.
#
# The Fortran reference executable builds normally (gfortran).  The C++
# side is validated by test_bindc.py because the standard diff harness
# cannot link a hand-written C caller into the generated .cpp.

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/bindc_c_interop")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran reference executable (gfortran + C caller) ─────
add_executable(f2c_bindc_c_interop_${FC_COMPILER}
    c_iface.f90
    ${CMAKE_CURRENT_SOURCE_DIR}/main.c)
set_target_properties(f2c_bindc_c_interop_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE C)
add_dependencies(all_fortran f2c_bindc_c_interop_${FC_COMPILER})

# ── 2) C++ placeholder (real validation in test_bindc.py) ─────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_bindc_c_interop_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_bindc_c_interop_cpp"
    COMMENT "bindc_c_interop: C++ placeholder (validated by test_bindc.py)")
add_custom_target(f2c_bindc_c_interop_cpp
    DEPENDS "${GEN_DIR}/f2c_bindc_c_interop_cpp")
add_dependencies(all_cpp f2c_bindc_c_interop_cpp)

# ── 3) Convert target (pipeline runs on the .f90) ─────────────
include(../../cmake/deepf2c_test.cmake)
deepf2c_add_convert(bindc_c_interop c_iface.f90)

# ── 4) CTest — scripted validation ────────────────────────────
add_test(NAME "bindc_c_interop"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_bindc.py"
        --name "bindc_c_interop"
        --build-dir "${CMAKE_BINARY_DIR}")
set_tests_properties("bindc_c_interop" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
