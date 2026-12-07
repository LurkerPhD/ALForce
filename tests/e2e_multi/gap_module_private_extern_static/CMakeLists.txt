# gap_module_private_extern_static — module 的 PRIVATE I/J 泄漏到 mod.h 的
# extern 声明；converted sub 在 -fno-automatic 下把同名局部 I/J 提升为文件级
# static → extern/static 冲突（LINK0.cpp 编译失败）。
#
# mod.f90 + sub.f90 都传给 pipeline（sub.cpp include mod.h，mod.f90 的符号
# 表可见）；mixed build 中 mod.f90 保持 native Fortran（mirrors MODEL_STUF
# .f03），sub.cpp 用 C++ 编译 → BUILD_FAIL。
#
# alforce:   FAIL (build: 'i' was declared 'extern' and later 'static')
# Fortran:   PASS (prints PASS PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_private_extern_static")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_private_extern_static_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_private_extern_static_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_private_extern_static_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──────
alforce_add_convert(gap_module_private_extern_static mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 stays native Fortran in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (MODEL_STUF stays .f03).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_private_extern_static_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_private_extern_static_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_private_extern_static_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_private_extern_static_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_private_extern_static_cpp f2c_gap_module_private_extern_static_convert)
add_dependencies(all_cpp f2c_gap_module_private_extern_static_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_private_extern_static"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_private_extern_static" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_private_extern_static" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
