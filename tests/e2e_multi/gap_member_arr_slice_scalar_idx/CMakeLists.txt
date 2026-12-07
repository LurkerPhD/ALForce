# gap_member_arr_slice_scalar_idx — 派生类型成员数组做列切片赋值时，第二维的
# 标量下标被生成 `range{kmode, kmode}`（2 维 slice_view），而左侧（模块数组
# 的列，标量下标）是 1 维 slice_view → slice_view<1> = slice_view<2> 无法编译
# → g++ BUILD_FAIL。
#
# Source: benchmarks/MYSTRAN/Source/LK4/LINK4.f90
#   EIGEN_VEC(1:NDOFL,IDX) = EIG_PARAMS(I)%EIGEN_VEC(1:NDOFL,KMODE)
# Prod cycle: LINK4  Failure: BUILD_FAIL
#   LINK4.cpp:770:214: error: no match for 'operator='
#     (operand types are 'f2c::fortran_array<double, 2>::slice_view<1>' and
#      'f2c::fortran_array<double, 2>::slice_view<2>')
#     eigen_vec.slice(f2c::range{1, ndofl}, idx) =
#         F2C_ABI_MODULE(model_stuf, eig_params)(i).eigen_vec.slice(
#             f2c::range{1, ndofl}, f2c::range{kmode, kmode});
#
# sub.f90 is converted to C++; gap_ev_mod.f90 (defines the derived type with
# the ALLOCATABLE member + the module arrays) and main.f90 stay native
# Fortran.  Both sides of the assignment select a single column (second
# index is a scalar), so the LHS slices to rank 1 while the RHS member-array
# slice is emitted as rank 2.
#
# alforce:   FAIL (BUILD_FAIL — no match for 'operator=' slice_view<1> vs
#            slice_view<2>)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 sub.f90 gap_ev_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_member_arr_slice_scalar_idx")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_member_arr_slice_scalar_idx_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_member_arr_slice_scalar_idx_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_member_arr_slice_scalar_idx_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files, so ModuleUsePass can
#       resolve the module-array types; only sub.f90 is linked as C++) ──
alforce_add_convert(gap_member_arr_slice_scalar_idx ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + gap_ev_mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_member_arr_slice_scalar_idx_cpp
    main.f90 ${GENERATED_CPP} gap_ev_mod.f90)
set_target_properties(f2c_gap_member_arr_slice_scalar_idx_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_member_arr_slice_scalar_idx_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_member_arr_slice_scalar_idx_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_member_arr_slice_scalar_idx_cpp f2c_gap_member_arr_slice_scalar_idx_convert)
add_dependencies(all_cpp f2c_gap_member_arr_slice_scalar_idx_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_member_arr_slice_scalar_idx"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_member_arr_slice_scalar_idx" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_member_arr_slice_scalar_idx" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
