# gap_absent_module_derived_type_member — USE'd module declaring the type is
# not in the conversion set (H008 untyped HirMemberAccess).
# Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_15.F90
#         + src/json_value_module.F90 / src/json_file_module.F90
# Prod cycle: test/jf_test_15   Failure: F2C_FAIL
#
# alforce: FAIL — the convert target produces no dtm_use.cpp
#   (error[H008]: unit 'DTM_USE' contains an untyped expression (HirMemberAccess)),
#   so the C++ executable has no such translation unit.
# gfortran: OK (driver + consumer + module, all native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS dtm_driver.f90 dtm_use.f90 dtm_mod.f90)

# ── 1) Fortran executable (all three files native) ────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_absent_module_derived_type_member")
add_executable(f2c_gap_absent_module_derived_type_member_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_absent_module_derived_type_member_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target — f2c_convert.txt lists ONLY dtm_use.f90 ──
# dtm_mod.f90 is passed so the helper can see it, but it is not listed in
# f2c_convert.txt and therefore stays Fortran (the layering rule).
alforce_add_convert(gap_absent_module_derived_type_member dtm_use.f90 dtm_mod.f90 dtm_driver.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: Fortran driver + Fortran module + generated .cpp ──
# dtm_mod.f90 is compiled into BOTH targets, so each needs its own module
# directory or ninja reports "multiple rules generate .../dtm_mod.mod".
set(GENERATED_CPP "${GEN_DIR}/dtm_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_absent_module_derived_type_member_cpp
    dtm_driver.f90 dtm_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_absent_module_derived_type_member_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_absent_module_derived_type_member_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_absent_module_derived_type_member_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_absent_module_derived_type_member_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_absent_module_derived_type_member_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_absent_module_derived_type_member"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_absent_module_derived_type_member" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_absent_module_derived_type_member" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_absent_module_derived_type_member;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
