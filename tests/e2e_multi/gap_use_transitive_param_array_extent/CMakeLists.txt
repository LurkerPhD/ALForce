# gap_use_transitive_param_array_extent — PARAMETER 经 USE 传递后作为局部数组
# 显式形状上界 → -fno-automatic 下生成文件级 static 数组，界引用裸名
# `metype` 无声明 → BUILD_FAIL。
#
# mod_a.f90 定义 PARAMETER METYPE（模拟 SCONTR.f03），mod_b.f90 USE 传递
# （模拟 MODEL_STUF.f03），sub.f90 USE MOD_B 后用 METYPE 声明局部数组
# NELREQ(METYPE)（模拟 OFP3_ELFE_2D.f90）。三个文件都转换为 C++，
# driver.f90 保持 native。
#
# alforce:   FAIL (build: 'metype' was not declared in this scope)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod_b.f90 mod_a.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_transitive_param_array_extent")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_use_transitive_param_array_extent_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_transitive_param_array_extent_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_use_transitive_param_array_extent_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod_a, mod_b, sub → C++) ─────
alforce_add_convert(gap_use_transitive_param_array_extent mod_a.f90 mod_b.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod_a/mod_b/sub.cpp C++) ─
# mod_a.f90/mod_b.f90 are also compiled into the Fortran reference target →
# each target writes its own .mod, so module directories MUST differ.
set(GENERATED_CPP
    "${GEN_DIR}/mod_a.cpp"
    "${GEN_DIR}/mod_b.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_use_transitive_param_array_extent_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_use_transitive_param_array_extent_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_transitive_param_array_extent_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_transitive_param_array_extent_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_use_transitive_param_array_extent_cpp f2c_gap_use_transitive_param_array_extent_convert)
add_dependencies(all_cpp f2c_gap_use_transitive_param_array_extent_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_transitive_param_array_extent"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_transitive_param_array_extent" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_transitive_param_array_extent" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
