# gap_derived_type_case_mismatch — a NATIVE module defines a derived type with
# an UPPER-CASE name; a converted subroutine USEs a module variable of that
# type.  Mirrors CC_STRN (using unit) + CC_OUTPUT_DESCRIBERS / DERIVED_DATA_TYPES
# (native modules, UPPER-CASE OUTPUT_TARGETS).
#
# Only sub.f90 is converted (f2c_convert.txt lists sub.f90 alone), so
# types_mod / desc_mod stay NATIVE Fortran and ModuleUsePass treats them as
# EXTERNAL.  sub.h re-emits `struct output_targets` (lower-cased) but emits the
# extern declaration as `extern OUTPUT_TARGETS F2C_ABI_MODULE(desc_mod, STRN_OUT)`
# (source case preserved).  C++ is case-sensitive → 'OUTPUT_TARGETS' does not
# name a type → BUILD_FAIL.
#
# alforce:   FAIL (build: 'OUTPUT_TARGETS' does not name a type)
# Fortran:   PASS (prints F T T)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 types.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_case_mismatch")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_case_mismatch_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_case_mismatch_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_case_mismatch_${FC_COMPILER})

# ── 2) Convert target (pipeline — sub.f90 only; f2c_convert.txt) ──
#    types.f90 + mod.f90 are passed here so the pipeline can locate them for
#    external-module scanning, but only sub.f90 (listed in f2c_convert.txt)
#    is actually converted, so both modules stay EXTERNAL (native Fortran).
alforce_add_convert(gap_derived_type_case_mismatch types.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 + types.f90 native, sub.cpp C++) ─
#    types.f90 and mod.f90 are compiled natively, mirroring the production
#    mixed build (DERIVED_DATA_TYPES / CC_OUTPUT_DESCRIBERS stay .f90).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_case_mismatch_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 types.f90)
set_target_properties(f2c_gap_derived_type_case_mismatch_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_case_mismatch_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_case_mismatch_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_case_mismatch_cpp f2c_gap_derived_type_case_mismatch_convert)
add_dependencies(all_cpp f2c_gap_derived_type_case_mismatch_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_case_mismatch"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_case_mismatch" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_case_mismatch" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
