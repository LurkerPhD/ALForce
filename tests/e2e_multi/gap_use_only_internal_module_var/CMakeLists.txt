# gap_use_only_internal_module_var — USE ... ONLY of a mutable module variable
# from a module that is ALSO in the converted input set (internal), unlike the
# gap_use_only_external_var family (module absent from the converted set).
#
# Both mod.f90 (pure-data module defining `fatal_err`) and sub.f90 (subroutine
# using it) are converted by the pipeline, so ModuleUsePass treats the module
# as INTERNAL.  The mixed build compiles the module as native Fortran (its
# stem stays native, mirroring SCONTR / IOUNT1 / PARAMS / MODEL_STUF in
# Source/Modules/), while sub.cpp references `fatal_err` as a bare identifier
# with no extern declaration → BUILD_FAIL.
#
# alforce:   FAIL (build: 'fatal_err' was not declared in this scope)
# Fortran:   PASS (prints 1 then 2)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_only_internal_module_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_use_only_internal_module_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_only_internal_module_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_use_only_internal_module_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 AND sub.f90 → C++) ──────────
#    Both files are passed to the pipeline, so the module is internal.
alforce_add_convert(gap_use_only_internal_module_var mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 is compiled natively in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (SCONTR stays .f03).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_use_only_internal_module_var_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_use_only_internal_module_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_only_internal_module_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_only_internal_module_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_use_only_internal_module_var_cpp f2c_gap_use_only_internal_module_var_convert)
add_dependencies(all_cpp f2c_gap_use_only_internal_module_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_only_internal_module_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_only_internal_module_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_only_internal_module_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
