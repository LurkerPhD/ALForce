# gap_matmul_slice_view — MATMUL 的实参是 module ALLOCATABLE 数组的切片
# USE-imported 模块数组是 native-Fortran descriptor（f2c::fortran_array），
# 其 slice() 返回 slice_view<2>，而 f2c::matmul 的重载只接受
# arr<T,2>/arr<T,1>，slice_view 无法匹配 → 模板实参推导失败 → BUILD_FAIL。
#
# 来源: benchmarks/MYSTRAN/Source/EMG/EMG8/JAC3D.f90
#   USE MODEL_STUF, ONLY : ELGP, XEL      ! XEL(:,:) ALLOCATABLE module 数组
#   JAC = MATMUL(DPSHG, XEL(:ELGP,1:3))   ! DPSHG(3,ELGP), JAC(3,3)
# 生成代码（BUILD_FAIL）:
#   jac = f2c::matmul(dpshg, xel.slice(f2c::range{1, ELGP}, f2c::range{1, 3}));
#   error: no matching function for call to 'matmul(f2c::arr<double,2>&,
#          f2c::fortran_array<double,2>::slice_view<2>)'
#
# 关键：module 必须保持原生 Fortran（XEL 才是 fortran_array）；若 module 也
# 转 C++，XEL 会变成 f2c::arr，slice 走不同路径（返回 arr<T,1>），报错点变为
# arr::operator=，不是 JAC3D 的报错 → 单文件测试无法精确复现，必须多文件。
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (BUILD_FAIL — matmul 无 slice_view 重载)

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

message(STATUS "  gap_matmul_slice_view: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_matmul_slice_view")

# ── 1) Fortran executable (reference) ────────────────────────
add_executable(f2c_gap_matmul_slice_view_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_matmul_slice_view_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — both mod.f90 and main.f90 so the
#       cross-file module-array reference reproduces) ──────────
alforce_add_convert(gap_matmul_slice_view mod.f90 main.f90)

# ── 3) C++ executable: native-Fortran mod.f90 + converted main.cpp.
#       mod.cpp is NOT linked (its strong __gap_mm_mod_MOD_xel
#       definition would clash with the Fortran object's BSS symbol) —
#       module storage comes from the Fortran object. ──
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_matmul_slice_view_cpp mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_matmul_slice_view_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_matmul_slice_view_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_matmul_slice_view_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_matmul_slice_view_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_matmul_slice_view_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_matmul_slice_view"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_matmul_slice_view" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_matmul_slice_view" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_matmul_slice_view;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
