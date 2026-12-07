# gap_cross_module_dtype_no_include_variant — discriminating variant: the
# USE-imported derived type (TYPE(V_TARGETS) from V_TYPES_MOD) is used ONLY
# in a LOCAL variable declaration inside the converted subroutine; the
# parameters are plain INTEGER.  The base test
# (gap_cross_module_dtype_no_include) exercises the derived type as a dummy
# argument; this variant proves the include generation reads the unit's
# declared-variable types (ctx.type_decls authority), not the parameter
# list — a proxy fix that only special-cases derived-type parameters would
# pass the base test but fail here with the same BUILD_FAIL
# ('v_targets' was not declared in this scope).
#
# Fortran: PASS (prints PASS)
# alforce: FAIL without the authority fix, PASS with it.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS v_mod.f90 v_sub.f90 v_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cross_module_dtype_no_include_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_cross_module_dtype_no_include_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cross_module_dtype_no_include_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_cross_module_dtype_no_include_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_cross_module_dtype_no_include_variant ${FORT_SRCS})

# ── 3) C++ executable (v_mod + v_main native, v_sub converted) ──
#    Mixed-build shape: the missing V_TYPES_MOD header makes the local
#    v_targets declaration a hard compile error.
set(GENERATED_CPP "${GEN_DIR}/v_sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_cross_module_dtype_no_include_variant_cpp
    ${GENERATED_CPP} v_mod.f90 v_main.f90)
set_target_properties(f2c_gap_cross_module_dtype_no_include_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_cross_module_dtype_no_include_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_cross_module_dtype_no_include_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_cross_module_dtype_no_include_variant_cpp
    f2c_gap_cross_module_dtype_no_include_variant_convert)
add_dependencies(all_cpp f2c_gap_cross_module_dtype_no_include_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cross_module_dtype_no_include_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cross_module_dtype_no_include_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cross_module_dtype_no_include_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
