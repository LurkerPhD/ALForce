# gap_module_stub_line_truncation — a MODULE converted to C++ whose stub
# declaration line exceeds the 132-column free-form limit.  deepf2c's step6
# renders the module declaration as ONE stub line and compiles the stub
# WITHOUT -ffree-line-length-none, so gfortran reports "Line truncated" and
# never emits <mod>.mod.  The still-Fortran consumer (consumer.f90) then
# fails to compile:
#
#   Fatal Error: Cannot open module file 'long_mod.mod' for reading at (1)
#
# Mirrors the MYSTRAN mixed-build break: Modules/OUTPUT4_MATRICES.f90 is
# PASS (C++) but its stub (CHARACTER PARAMETER arrays ALLOW_OU4_*_NAMES,
# > 132 cols) fails to compile, so Interfaces/LINK0_Interface.f90 (still
# Fortran) fails with "Cannot open module file 'output4_matrices.mod'".
#
# Fortran:   PASS (prints CCCC... then LLLL..., needs -ffree-line-length-none)
# deepf2c:   FAIL (BUILD_FAIL — gfortran compiling consumer.f90 cannot find
#                  long_mod.mod because the stub compile was truncated)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_line_truncation")

# ── 1) Fortran reference executable (all Fortran) ──────────────
# mod.f90's PARAMETER line exceeds 132 columns; the mixed build compiles
# MYSTRAN sources with -ffree-line-length-none, so the reference must too
# (ifort: -extend-source).
add_executable(f2c_gap_module_stub_line_truncation_${FC_COMPILER} ${FORT_SRCS})
if(FC_COMPILER MATCHES "gfortran")
    set_source_files_properties(mod.f90 PROPERTIES COMPILE_FLAGS "-ffree-line-length-none")
else()
    set_source_files_properties(mod.f90 PROPERTIES COMPILE_FLAGS "-extend-source")
endif()
set_target_properties(f2c_gap_module_stub_line_truncation_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_line_truncation_${FC_COMPILER})

# ── 2) Convert target (pipeline — only mod.f90 → C++, per f2c_convert.txt) ─
deepf2c_add_convert(gap_module_stub_line_truncation ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + consumer.f90 native, mod.cpp C++) —─
#    consumer.f90 USEs long_mod, whose .mod the pipeline never emitted
#    (stub compile truncated) → gfortran BUILD_FAIL.
set(GENERATED_CPP "${GEN_DIR}/mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_line_truncation_cpp
    driver.f90 consumer.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_line_truncation_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_line_truncation_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_line_truncation_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_line_truncation_cpp f2c_gap_module_stub_line_truncation_convert)
add_dependencies(all_cpp f2c_gap_module_stub_line_truncation_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_line_truncation"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_line_truncation" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_line_truncation" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
