# gap_member_arr_slice_scalar_idx_variant — 判别变体：派生类型成员数组
# 做混合切片时，标量下标出现在**中间维**（非末维）也必须 rank-reducing。
#
#   A3(1:N,K,1:N) = P3(1)%M3(1:N,KMODE,1:N)
#
# 主算例 gap_member_arr_slice_scalar_idx 只覆盖 2 维成员数组、末维标量
# （EIGEN_VEC(1:N,KMODE)）。一个只对"末维标量"或"2 维数组"生效的代理修法
# 能通过主算例，却会在这里把中间维标量生成 range（slice_view<3> vs
# slice_view<2>）→ g++ BUILD_FAIL。此变体锁定语义：任意维的标量下标都
# 折叠该维（与 _lower_array_slice 的 kind="index" 一致）。
#
# alforce:   PASS (fixed — mixed member slice rank-reduces at any dim)
# Fortran:   PASS (prints PASS)
#
# Source: benchmarks/MYSTRAN/Source/LK4/LINK4.f90 变体（EIGEN_VEC 三维化 +
# 标量移到中间维），判别 gap_member_arr_slice_scalar_idx 的代理修法。

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 sub.f90 gap_ev3_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_member_arr_slice_scalar_idx_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_member_arr_slice_scalar_idx_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_member_arr_slice_scalar_idx_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_member_arr_slice_scalar_idx_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files, so ModuleUsePass can
#       resolve the module-array types; only sub.f90 is linked as C++) ──
alforce_add_convert(gap_member_arr_slice_scalar_idx_variant ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + gap_ev3_mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_member_arr_slice_scalar_idx_variant_cpp
    main.f90 ${GENERATED_CPP} gap_ev3_mod.f90)
set_target_properties(f2c_gap_member_arr_slice_scalar_idx_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_member_arr_slice_scalar_idx_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_member_arr_slice_scalar_idx_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_member_arr_slice_scalar_idx_variant_cpp f2c_gap_member_arr_slice_scalar_idx_variant_convert)
add_dependencies(all_cpp f2c_gap_member_arr_slice_scalar_idx_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_member_arr_slice_scalar_idx_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_member_arr_slice_scalar_idx_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_member_arr_slice_scalar_idx_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
