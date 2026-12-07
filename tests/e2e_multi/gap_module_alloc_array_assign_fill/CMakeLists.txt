# gap_module_alloc_array_assign_fill — USE 导入的模块 ALLOCATABLE 数组做整数组
# 赋值（rhs 为数组）时，alforce 把 `me = arr` 无条件 lower 成 `me.fill(arr)`；
# fill() 只接受标量，传入 f2c::arr 无法编译 → g++ BUILD_FAIL。
#
# Source: benchmarks/MYSTRAN/Source/LK4/LINK4.f90
#   USE SPARSE_MATRICES, ONLY : I_KLL, J_KLL, KLL, ...
#   ...
#   I_KLL = I_KLL_BAK   ! I_KLL is a USE-imported module ALLOCATABLE array
#   J_KLL = J_KLL_BAK
#   KLL   = KLL_BAK
# Prod cycle: LINK4  Failure: BUILD_FAIL
#   LINK4.cpp:401:28: error: cannot convert 'f2c::arr<int, 1>' to 'const int&'
#     i_kll.fill(i_kll_bak);
#   (same error for j_kll.fill(j_kll_bak) and kll.fill(kll_bak))
#
# sub.f90 is converted to C++; mod.f90 (defines the ALLOCATABLE arrays) and
# main.f90 stay native Fortran — the mixed-build shape that makes I_KLL a
# native-Fortran module descriptor (`F2C_ABI_MODULE(gap_kll_mod, i_kll)`),
# where stmt_hir._lower_module_array_whole_assign lowers the whole-array
# assignment to `.fill(val)` regardless of whether val is a scalar.
#
# alforce:   FAIL (BUILD_FAIL — cannot convert 'f2c::arr<int, 1>' to 'const int&')
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 sub.f90 gap_kll_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_alloc_array_assign_fill")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_alloc_array_assign_fill_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_alloc_array_assign_fill_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_alloc_array_assign_fill_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files, so ModuleUsePass can
#       resolve the module-array types; only sub.f90 is linked as C++) ──
alforce_add_convert(gap_module_alloc_array_assign_fill ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_alloc_array_assign_fill_cpp
    main.f90 ${GENERATED_CPP} gap_kll_mod.f90)
set_target_properties(f2c_gap_module_alloc_array_assign_fill_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_alloc_array_assign_fill_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_alloc_array_assign_fill_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_alloc_array_assign_fill_cpp f2c_gap_module_alloc_array_assign_fill_convert)
add_dependencies(all_cpp f2c_gap_module_alloc_array_assign_fill_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_alloc_array_assign_fill"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_alloc_array_assign_fill" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_alloc_array_assign_fill" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
