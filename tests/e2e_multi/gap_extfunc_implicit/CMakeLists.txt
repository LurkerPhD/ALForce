# gap_extfunc_implicit — EXTERNAL function type inference with IMPLICIT
# Tests that alforce respects IMPLICIT INTEGER (A-Z) when inferring the
# return type of an EXTERNAL function, rather than using default rules.
#
# caller.f has IMPLICIT INTEGER (A-Z) + EXTERNAL CFUNC.
# CFUNC starts with 'C' — default rules say REAL, IMPLICIT says INTEGER.
# alforce must use the IMPLICIT rule for temp variable types.
#
# lib.f stays native Fortran; only caller.f is converted to C++.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f caller.f lib.f)

# Fortran executable
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_extfunc_implicit")
add_executable(f2c_gap_extfunc_implicit_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_extfunc_implicit_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

# Convert target (pipeline — process caller.f for C++ generation)
alforce_add_convert(gap_extfunc_implicit caller.f)

# C++ executable: caller.cpp (C++) + driver.f + lib.f (native Fortran)
set(GENERATED_CPP "${GEN_DIR}/caller.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_extfunc_implicit_cpp driver.f ${GENERATED_CPP} lib.f)
set_target_properties(f2c_gap_extfunc_implicit_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_extfunc_implicit_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_extfunc_implicit_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_extfunc_implicit_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_extfunc_implicit_cpp)

# CTest comparison
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_extfunc_implicit"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_extfunc_implicit" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_extfunc_implicit" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
