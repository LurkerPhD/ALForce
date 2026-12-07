# gap_module_alloc_section_arg — module 中 ALLOCATABLE 数组的 section 作为实参
# 传给 explicit-shape 形参时，alforce 生成 `f2c_arg(xel.slice(...))`，而
# USE-imported 模块数组是 native-Fortran descriptor（f2c::fortran_array），
# 其 slice() 返回 slice_view（无 data() 成员），f2c_arg 的 fallback 重载把
# slice_view 结构体自身地址当作数据指针传给被调子程序，被调子程序把结构体
# 内存当 double 数组读 → 输出垃圾值 → DIFF。
#
# 来源: benchmarks/MYSTRAN/Source/UTIL/PARAM_CORDS_ACT_CORDS.f90
#   USE MODEL_STUF, ONLY : XEL          ! XEL(:,:) ALLOCATABLE module 数组
#   CALL MATMULT_FFF_T ( PSH_MAT, XEL(1:ELGP,:), ELGP, IORD*IORD, 3, XEA )
# 生成代码:
#   F2C_ABI_PROC(matmult_fff_t)(psh_mat.data(),
#       f2c_arg(xel.slice(f2c::range{1, elgp}, f2c::range{1, 0})), ...)
# xel 是 f2c::fortran_array<f2c_r8,2>，slice 返回 slice_view 结构体，
# f2c_arg 返回 &slice_view → MATMULT_FFF_T 把结构体内存当 B 矩阵读。
# XEL(1:4,:) 非连续（XEL 声明 (8,3)，取前 4 行全部 3 列，列间有 gap），
# 故 gfortran 会 pack 成临时数组传参，C++ 侧必须等价拷贝（to_arr()）。
#
# 关键：module 必须保持原生 Fortran（XEL 才是 fortran_array）；若 module 也
# 转 C++，XEL 会变成 f2c::arr，其 slice 走拷贝路径返回 arr<T,1>（有 data()），
# f2c_arg 正确取数据指针 — 单文件测试无法复现，必须多文件。
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (DIFF — C(1,1)= 垃圾值，约 5.4e-310)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod.f90 main.f90)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  gap_module_alloc_section_arg: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_alloc_section_arg")

# ── 1) Fortran executable (reference) ────────────────────────
add_executable(f2c_gap_module_alloc_section_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_alloc_section_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — both mod.f90 and main.f90 so the
#       cross-file module-array reference reproduces) ──────────
alforce_add_convert(gap_module_alloc_section_arg mod.f90 main.f90)

# ── 3) C++ executable: native-Fortran mod.f90 + converted main.cpp.
#       mod.cpp is NOT linked (its strong __gap_slice_mod_MOD_xel
#       definition would clash with the Fortran object's BSS symbol) —
#       module storage comes from the Fortran object. ──
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_alloc_section_arg_cpp mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_alloc_section_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_module_alloc_section_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_module_alloc_section_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_module_alloc_section_arg_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_alloc_section_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_alloc_section_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_alloc_section_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_alloc_section_arg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_module_alloc_section_arg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
