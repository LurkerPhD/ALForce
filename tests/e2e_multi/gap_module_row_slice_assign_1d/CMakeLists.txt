# gap_module_row_slice_assign_1d — USE-imported external-module 2D array row
# slice assigned to a local 1D array:
#   NORMAL = GRID_SNORM(BGRID(GP),:)
# alforce lowers this to `normal = grid_snorm.slice(bgrid(gp), range{0,0})`
# (fortran_array slice_view<1>), but f2c::arr<double,1>::operator= only
# accepts scalars/arrays → the slice_view cannot be converted to double in
# assignment → BUILD_FAIL, mirroring MITC_INITIALIZE.cpp's compile error
# (sub.f90 converted; mod.f90 + driver.f90 stay native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_row_slice_assign_1d")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_row_slice_assign_1d_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_row_slice_assign_1d_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_row_slice_assign_1d_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_module_row_slice_assign_1d sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_row_slice_assign_1d_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_row_slice_assign_1d_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_row_slice_assign_1d_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_row_slice_assign_1d_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_row_slice_assign_1d_cpp f2c_gap_module_row_slice_assign_1d_convert)
add_dependencies(all_cpp f2c_gap_module_row_slice_assign_1d_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_row_slice_assign_1d"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_row_slice_assign_1d" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_row_slice_assign_1d" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
