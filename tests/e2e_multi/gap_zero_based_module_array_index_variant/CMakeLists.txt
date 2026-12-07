# gap_zero_based_module_array_index_variant — cross-file access to a
# MULTI-DIMENSIONAL module array with MIXED non-1 lower bounds
# (GRID(0:2, -1:3)) from a converted subroutine.
#
# mod.f90 (module with the mixed-bound array) and sub.f90 (using unit) are
# both converted by the pipeline, so ModuleUsePass resolves GAP_VARIANT_MOD
# internally.  In the mixed build mod.f90 stays native Fortran, so sub.cpp
# references `extern f2c_integer F2C_ABI_MODULE(gap_variant_mod, grid)[]`
# and must lower GRID(1,1) to `grid[(1 - 0) * (3 - (-1) + 1) + (1 - (-1))]`
# = grid[7] — EACH dimension re-based by ITS OWN lower bound.  A lazy proxy
# that handles only the first (0-based) dim, or defaults every dim to 1,
# reads the wrong element (e.g. grid[5] = GRID(1,-1) = -1) → DIFF.
#
# alforce:   fixed — R= 101 / POSITIVE (was DIFF under a first-dim-only fix)
# Fortran:   PASS (prints R= 101 / POSITIVE)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_zero_based_module_array_index_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_zero_based_module_array_index_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_zero_based_module_array_index_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_zero_based_module_array_index_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
#    Both files are passed to the pipeline, so the module is internal.
alforce_add_convert(gap_zero_based_module_array_index_variant mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 is compiled natively in the mixed build even though it is in
#    the convert list, mirroring the production mixed build.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_zero_based_module_array_index_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_zero_based_module_array_index_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_zero_based_module_array_index_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_zero_based_module_array_index_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_zero_based_module_array_index_variant_cpp f2c_gap_zero_based_module_array_index_variant_convert)
add_dependencies(all_cpp f2c_gap_zero_based_module_array_index_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_zero_based_module_array_index_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_zero_based_module_array_index_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_zero_based_module_array_index_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
