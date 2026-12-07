# gap_param_contains_dummy_extent — CONTAINS 内部过程的数组假参 shape 引用
# USE 导入的 PARAMETER；alforce 在假参 void* 重建路径发出裸名 meldts
# （LINK0.cpp ELDT_PROC_FOR_RESTART 场景）。
#
# mod.f90 + sub.f90 都传给 pipeline；mixed build 中 mod.f90 保持 native
# Fortran（mirrors SCONTR.f03），sub.cpp 用 C++ 编译 → BUILD_FAIL。
#
# alforce:   FAIL (build: 'meldts' was not declared in this scope)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_param_contains_dummy_extent")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_param_contains_dummy_extent_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_param_contains_dummy_extent_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_param_contains_dummy_extent_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──────
alforce_add_convert(gap_param_contains_dummy_extent mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_param_contains_dummy_extent_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_param_contains_dummy_extent_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_param_contains_dummy_extent_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_param_contains_dummy_extent_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_param_contains_dummy_extent_cpp f2c_gap_param_contains_dummy_extent_convert)
add_dependencies(all_cpp f2c_gap_param_contains_dummy_extent_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_param_contains_dummy_extent"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_param_contains_dummy_extent" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_param_contains_dummy_extent" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
