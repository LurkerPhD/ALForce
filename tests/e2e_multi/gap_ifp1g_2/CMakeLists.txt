# gap_ifp1g_2 — SUBROUTINE CASE (case.f) 的 ABI 名 "case_" 在批量转换
# (多文件共享符号表) 中与 ifp1g.f 的 dummy 参数 CASE 冲突:
# LowerToCppIRPass._survey_units 把参数符号 cpp_name 改为 "case_var"
# (引用处), 但参数 deref 处用 safe_ident 名查符号表失败回退 "case_"
# (声明处) → 'case_var' was not declared (BUILD_FAIL)。
# 单文件转换 ifp1g.f 不触发 — 必须 case.f + ifp1g.f 一起批量转换,
# 这正是生产 baseline 重新转换所有 PASS stem 的机制。

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS case.f ifp1g.f main.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_ifp1g_2")
add_executable(f2c_gap_ifp1g_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_ifp1g_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_ifp1g_2 ${FORT_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all files converted) ────────────────
set(GENERATED_CPP
    "${GEN_DIR}/case.cpp"
    "${GEN_DIR}/ifp1g.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_ifp1g_2_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_ifp1g_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_ifp1g_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_ifp1g_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_ifp1g_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_ifp1g_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_ifp1g_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_ifp1g_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_ifp1g_2" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
