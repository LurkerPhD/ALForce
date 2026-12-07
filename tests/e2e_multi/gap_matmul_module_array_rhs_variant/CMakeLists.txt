# gap_matmul_module_array_rhs_variant — discriminating variant: external
# module arrays as DOT_PRODUCT operands and as the whole-assignment target
# of a non-matmul array-valued intrinsic (TRANSPOSE).
#
# alforce:   FAIL before the fix (bare C array double[4] / double[24] has no
#            to_arr() → no dot_product overload matches; per-element fill
#            loop cannot consume transpose's f2c::arr result)
# Fortran:   PASS (prints 6.4000000000000000E+01 and 3.0000000000000000E+01)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_matmul_module_array_rhs_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_matmul_module_array_rhs_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_matmul_module_array_rhs_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_matmul_module_array_rhs_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_matmul_module_array_rhs_variant sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_matmul_module_array_rhs_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_matmul_module_array_rhs_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_matmul_module_array_rhs_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_matmul_module_array_rhs_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_matmul_module_array_rhs_variant_cpp f2c_gap_matmul_module_array_rhs_variant_convert)
add_dependencies(all_cpp f2c_gap_matmul_module_array_rhs_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_matmul_module_array_rhs_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_matmul_module_array_rhs_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_matmul_module_array_rhs_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
