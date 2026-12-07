# gap_module_array_expr_bare — module GAP_M (mod.f90) 声明一个定长 CHARACTER
# 数组 ELMTYP(3)。sub.f90 USE 导入后在 IF 条件比较中读取 ELMTYP(I)（从未作为
# 赋值右值出现），复现 OFP3_STRE_NO_PCOMP.f90:
#   USE MODEL_STUF, ONLY: ... ELMTYP ...
#   IF (ETYPE(J) == ELMTYP(I)) THEN
# alforce 对「仅在表达式中被读取、从未被赋值」的 module 数组变量发出 bare name
#   elmtyp(i)
# 而 .h 里的 extern 声明是
#   extern f2c::fstring<8> F2C_ABI_MODULE(gap_m, elmtyp)[];
# → 生成的 sub.cpp 引用未声明的 `elmtyp` → BUILD_FAIL。
#
# mod.f90 stays native Fortran in the mixed build (mirrors MODEL_STUF.f03),
# while sub.f90 is converted to C++ (mirrors OFP3_STRE_NO_PCOMP.f90).
#
# alforce:   FAIL (build: 'elmtyp' not declared in this scope)
# Fortran:   PASS (prints " MATCH")

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_array_expr_bare")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_array_expr_bare_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_array_expr_bare_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_array_expr_bare_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──────
#    Both files are passed to the pipeline so the module symbol table is
#    populated (mirrors MODEL_STUF.f03 + OFP3_STRE_NO_PCOMP.f90 being converted
#    together).
alforce_add_convert(gap_module_array_expr_bare mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 stays native Fortran in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (MODEL_STUF stays .f03).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_array_expr_bare_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_array_expr_bare_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_array_expr_bare_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_array_expr_bare_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_array_expr_bare_cpp f2c_gap_module_array_expr_bare_convert)
add_dependencies(all_cpp f2c_gap_module_array_expr_bare_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_array_expr_bare"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_array_expr_bare" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_array_expr_bare" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
