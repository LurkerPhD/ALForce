# gap_module_row_slice_assign_1d_variant — discriminating variant: 2-D
# deferred-shape module array section assigned to a local 2-D array:
#   MAT = GRID_SNORM2(1:2, 2:3)
# alforce lowers this to `mat = grid_snorm2.slice({1, 2}, {2, 3})`
# (fortran_array slice_view<2>), the rank-2 mirror of the main test's
# rank-1 row slice (slice_view<1>).  A proxy fix that special-cases the
# 1-D row-slice assignment (slice_view<1>-only operator=, or a
# lowering-level .to_arr() patch for the mixed scalar+range shape) still
# fails to compile this rank-2 all-range section; the root-cause fix
# (f2c::arr accepts any array operand exposing to_arr(), whatever its
# rank) passes both.  sub.f90 converted; mod.f90 + driver.f90 stay native
# Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_row_slice_assign_1d_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_row_slice_assign_1d_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_row_slice_assign_1d_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_row_slice_assign_1d_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_row_slice_assign_1d_variant sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_row_slice_assign_1d_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_row_slice_assign_1d_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_row_slice_assign_1d_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_row_slice_assign_1d_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_row_slice_assign_1d_variant_cpp f2c_gap_module_row_slice_assign_1d_variant_convert)
add_dependencies(all_cpp f2c_gap_module_row_slice_assign_1d_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_row_slice_assign_1d_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_row_slice_assign_1d_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_row_slice_assign_1d_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
