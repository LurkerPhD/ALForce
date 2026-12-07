# gap_module_const_scalar_arg — module PARAMETER constant passed as a scalar
# actual argument gets inlined to a literal yet still address-of-wrapped.
#
# Extracted from benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
# (BUILD_FAIL stem): `CALL MATADD_SSS(..., KLL, ONE, '-sigma*MLL', ...)` where
# ONE is `USE CONSTANTS_1, ONLY : ONE` — a cross-file module PARAMETER.
#
# alforce lowers the module constant reference to the literal `1.0E0` but the
# scalar-arg ABI wrapper still emits `&1.0E0` (lvalue required as unary '&'),
# so the generated C++ fails to compile.  The cross-file module import is
# required to reproduce: single-file PARAMETER constants keep their storage
# (emitted as `f2c_r8 one = ...`) and do not trigger the bug.
#
# Fortran: PASS (prints A= 1.0000000000000000  B= 2.0000000000000000)
# alforce: FAIL (BUILD_FAIL — `lvalue required as unary '&' operand`)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS constants.f main.f subs.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_const_scalar_arg")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_const_scalar_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_const_scalar_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_const_scalar_arg_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ───────
alforce_add_convert(gap_module_const_scalar_arg constants.f main.f subs.f)

# ── 3) C++ executable (main.cpp provides int main()) ───────────
set(GENERATED_CPP
    "${GEN_DIR}/constants.cpp"
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/subs.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_const_scalar_arg_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_const_scalar_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_const_scalar_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_const_scalar_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_const_scalar_arg_cpp f2c_gap_module_const_scalar_arg_convert)
add_dependencies(all_cpp f2c_gap_module_const_scalar_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_const_scalar_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_const_scalar_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_const_scalar_arg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_module_const_scalar_arg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
