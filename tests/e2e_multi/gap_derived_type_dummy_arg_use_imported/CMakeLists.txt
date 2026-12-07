include(../../cmake/alforce_test.cmake)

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
alforce_add_convert(gap_derived_type_dummy_arg_use_imported types.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, sub.cpp C++) ─────────
#    compute_targets_mod is defined in sub.f90, which is converted to C++ and
#    no longer emits compute_targets_mod.mod, so the native driver's `use
#    compute_targets_mod` would fail with "Cannot open module file".  The
#    mod-only target below (section 3.5) re-emits types_mod.mod and
#    compute_targets_mod.mod WITHOUT linking their object files — sub.cpp
#    provides the compute_output_targets symbol via F2C_ABI_MODULE, so
#    linking sub.o/types.o would duplicate it.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_dummy_arg_use_imported_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_derived_type_dummy_arg_use_imported_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_dummy_arg_use_imported_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_dummy_arg_use_imported_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_dummy_arg_use_imported_cpp f2c_gap_derived_type_dummy_arg_use_imported_convert)
add_dependencies(all_cpp f2c_gap_derived_type_dummy_arg_use_imported_cpp)

# ── 3.5) Mod-only target: emit .mod for the converted modules ──
#    Compile-only, never linked: compute_targets_mod is defined in sub.f90,
#    which is converted to C++ and no longer emits compute_targets_mod.mod,
#    so the native driver's `use compute_targets_mod` would fail with
#    "Cannot open module file".  The two module sources are compiled here to
#    the driver's module directory, but the object files are NOT linked —
#    sub.cpp provides the compute_output_targets symbol via F2C_ABI_MODULE
#    (same mangled name as the Fortran object would produce, so linking both
#    would duplicate it).
set(MODONLY_OUT
    "${GEN_DIR}/mod_cpp/types_mod.mod"
    "${GEN_DIR}/mod_cpp/compute_targets_mod.mod")
separate_arguments(_F2C_FORT_FLAGS_LIST UNIX_COMMAND "${F2C_FORT_FLAGS}")
add_custom_command(
    OUTPUT ${MODONLY_OUT}
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}/mod_cpp"
    COMMAND ${CMAKE_Fortran_COMPILER} ${_F2C_FORT_FLAGS_LIST}
        ${FORT_MOD_PREFIX} "${GEN_DIR}/mod_cpp"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/types.f90"
        -o "${GEN_DIR}/mod_cpp/types_modonly.o"
    COMMAND ${CMAKE_Fortran_COMPILER} ${_F2C_FORT_FLAGS_LIST}
        ${FORT_MOD_PREFIX} "${GEN_DIR}/mod_cpp"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/sub.f90"
        -o "${GEN_DIR}/mod_cpp/sub_modonly.o"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/types.f90"
            "${CMAKE_CURRENT_SOURCE_DIR}/sub.f90"
    COMMENT "[f2c] gap_derived_type_dummy_arg_use_imported mod-only .mod emit")
add_custom_target(f2c_gap_derived_type_dummy_arg_use_imported_modonly
    DEPENDS ${MODONLY_OUT})
add_dependencies(f2c_gap_derived_type_dummy_arg_use_imported_cpp
    f2c_gap_derived_type_dummy_arg_use_imported_modonly)
# Ninja orders the executable's driver.f90.o against the .mod outputs only
# through an explicit file-level edge (the target-level add_dependencies
# above alone does not order sub-edges); OBJECT_DEPENDS pins the driver
# compile to the two .mod files this target emits.
set_property(SOURCE driver.f90 APPEND PROPERTY
    OBJECT_DEPENDS ${MODONLY_OUT})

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
