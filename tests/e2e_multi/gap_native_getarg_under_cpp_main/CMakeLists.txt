# gap_native_getarg_under_cpp_main — converted PROGRAM (C++ weak main) +
# native Fortran subroutine calling GET_COMMAND_ARGUMENT.
#
# Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/test/unit/main.f90
#         (calls mctc-lib src/mctc/env/system.f90 get_argument)
# Prod cycle: build/_deps/multicharge-src/test/unit/main.f90
#             failure: CRASHED (suite lost its argument; ctest exited 8)
#
# Fortran:   PASS (STATUS=0, LENGTH>0)
# alforce:   FAIL (DIFF: native GET_COMMAND_ARGUMENT sees STATUS=42, LENGTH=0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 argprobe.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_native_getarg_under_cpp_main")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_native_getarg_under_cpp_main_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_native_getarg_under_cpp_main_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_native_getarg_under_cpp_main_${FC_COMPILER})

# ── 2) Convert target (pipeline — only main.f90 → C++) ────────
alforce_add_convert(gap_native_getarg_under_cpp_main main.f90)

# ── 3) C++ executable (main.cpp converted; argprobe.f90 native Fortran) ──
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_native_getarg_under_cpp_main_cpp
    ${GENERATED_CPP} argprobe.f90)
set_target_properties(f2c_gap_native_getarg_under_cpp_main_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_native_getarg_under_cpp_main_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_native_getarg_under_cpp_main_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_native_getarg_under_cpp_main_cpp f2c_gap_native_getarg_under_cpp_main_convert)
add_dependencies(all_cpp f2c_gap_native_getarg_under_cpp_main_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_native_getarg_under_cpp_main"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_native_getarg_under_cpp_main" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_native_getarg_under_cpp_main" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
