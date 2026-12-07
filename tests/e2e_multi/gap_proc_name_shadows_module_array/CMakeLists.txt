# gap_proc_name_shadows_module_array — global procedure name shadows a
# USE-imported module ALLOCATABLE array.
#
# Source: benchmarks/MYSTRAN/Source/LK1/L1B/GRID_PROC.f90 (CRASHED
# 103_one_subcase.bdf, build_mystran/bisect_logs/014.log).
#
# MYSTRAN has SUBROUTINE GRID (module procedure of BANDIT_MODULE,
# Source/Modules/BANDIT/BANDIT_MODULE.f) and, in a different file,
# MODEL_STUF's ALLOCATABLE array GRID(:,:).  SymbolCollector registers the
# module procedure as a GLOBAL procedure symbol; in GRID_PROC.f90 the
# USE-imported array GRID then resolves to that procedure symbol
# (is_procedure=True, is_array=False) instead of the module array:
#   - GRID(I,1) is modeled as a HirFunctionCall returning f2c_real;
#   - the whole-array actual in CALL SORT_GRID_RGRID(...,GRID,...) is
#     ABI-classified as a scalar → passes &grid (the Fortran array
#     descriptor address) instead of grid.base() (the data pointer).
# SORT_GRID_RGRID's dummy IARRAY(NSIZE,MGRID) is an explicit-shape array
# (data-pointer ABI), so the sort writes into the descriptor, corrupting
# its base_addr; the next GRID(I,1) access segfaults.
#
# Minimal repro: module mdata (ALLOCATABLE grid(:,:)) + module bandit_mod
# with CONTAINS SUBROUTINE GRID (same name) + explicit-shape rank-2 dummy
# callee mysort + a driver that passes the whole array as an actual.
#
# alforce:   FAIL (runtime crash — mysort receives &grid, the descriptor
#            address; Fortran reference prints "grid after call: 999 1 2")
# Fortran:   PASS

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 mod.f90 bandit_mod.f90 mysort.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_proc_name_shadows_module_array")

# ── 1) Fortran reference executable (all Fortran) ─────────────
add_executable(f2c_gap_proc_name_shadows_module_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_proc_name_shadows_module_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")

# ── 2) Convert target (pipeline — all four files → C++) ──
alforce_add_convert(gap_proc_name_shadows_module_array main.f90 mod.f90 bandit_mod.f90 mysort.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all four converted files) ──────────────
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/bandit_mod.cpp"
    "${GEN_DIR}/mysort.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_proc_name_shadows_module_array_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_proc_name_shadows_module_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_proc_name_shadows_module_array_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_proc_name_shadows_module_array_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_proc_name_shadows_module_array_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_proc_name_shadows_module_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_proc_name_shadows_module_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_proc_name_shadows_module_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_proc_name_shadows_module_array" PROPERTIES
    TIMEOUT 120
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
