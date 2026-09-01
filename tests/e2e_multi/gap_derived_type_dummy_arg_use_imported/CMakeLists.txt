include(../../cmake/deepf2c_test.cmake)

# gap_derived_type_dummy_arg_use_imported — derived-type DUMMY argument whose
# type is USE-imported from another module.  types.f90 (defines output_targets)
# and sub.f90 (module subroutine with TYPE(output_targets) dummy) are converted
# by the pipeline; in the mixed build types.f90 stays native Fortran (mirroring
# DERIVED_DATA_TYPES in MYSTRAN, whose stem stays .f90), so sub.cpp's
# static_cast<output_targets*> has no struct definition → BUILD_FAIL, mirroring
# COMPUTE_OUTPUT_TARGETS.cpp:22.

set(FORT_SRCS driver.f90 sub.f90 types.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_dummy_arg_use_imported")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_dummy_arg_use_imported_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_dummy_arg_use_imported_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_dummy_arg_use_imported_${FC_COMPILER})

# ── 2) Convert target (pipeline — types.f90 + sub.f90 → C++) ──
deepf2c_add_convert(gap_derived_type_dummy_arg_use_imported types.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + types.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_dummy_arg_use_imported_cpp
    driver.f90 ${GENERATED_CPP} types.f90)
set_target_properties(f2c_gap_derived_type_dummy_arg_use_imported_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_dummy_arg_use_imported_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_derived_type_dummy_arg_use_imported_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_derived_type_dummy_arg_use_imported_cpp f2c_gap_derived_type_dummy_arg_use_imported_convert)
add_dependencies(all_cpp f2c_gap_derived_type_dummy_arg_use_imported_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_dummy_arg_use_imported"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_dummy_arg_use_imported" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_dummy_arg_use_imported" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
