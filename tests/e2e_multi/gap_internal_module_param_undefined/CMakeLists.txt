# gap_internal_module_param_undefined — USE ... ONLY of a PARAMETER constant
# from a pure-data module that IS in the converted input set (internal), so
# the constant is treated as a cross-file file-scope global.
#
# Both mod.f90 (pure-data module defining the PARAMETER `zero`) and sub.f90
# (subroutine using it) are converted by the pipeline, mirroring CONSTANTS_1
# being passed to run_pipeline.py alongside EMG/EXPAND_MASS_DOFS.f90.  The
# mixed build compiles the module as native Fortran (its stem stays TODO),
# while sub.cpp emits `extern f2c_r8 zero_` + a reference.  Because the module
# has no procedures, its own .cpp is empty and never defines `zero_` →
# undefined reference at link time, mirroring EXPAND_MASS_DOFS.cpp referencing
# ZERO from CONSTANTS_1.
#
# alforce:   FAIL (build: undefined reference to `zero_')
# Fortran:   PASS (prints PASS then 0.0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_internal_module_param_undefined")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_internal_module_param_undefined_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_internal_module_param_undefined_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_internal_module_param_undefined_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 AND sub.f90 → C++) ──────────
#    Both files are passed to the pipeline, so the module is internal.
alforce_add_convert(gap_internal_module_param_undefined mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 is compiled natively in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (CONSTANTS_1 stays
#    native .f90).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_internal_module_param_undefined_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_internal_module_param_undefined_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_internal_module_param_undefined_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_internal_module_param_undefined_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_internal_module_param_undefined_cpp f2c_gap_internal_module_param_undefined_convert)
add_dependencies(all_cpp f2c_gap_internal_module_param_undefined_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_internal_module_param_undefined"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_internal_module_param_undefined" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_internal_module_param_undefined" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
