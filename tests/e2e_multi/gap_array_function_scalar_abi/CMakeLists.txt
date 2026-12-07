# gap_array_function_scalar_abi — an array-valued external function is
# lowered to a scalar ABI by alforce.  The converted caller emits
# `e = fn(r, s, t)` with fn declared `f2c_r8 fn(void*, void*, void*)`, but
# gfortran's array-function ABI passes the result back through a hidden
# first argument (`void fn_(ret_ptr, ...)`).  The mismatched call writes the
# result over the caller's argument area → SIGSEGV in the mixed build.
#
# Fortran:   PASS (prints E11=1 E22=2 E33=3)
# alforce:   FAIL (C++ exe crashes with SIGSEGV)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 caller.f90 arrfn.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_array_function_scalar_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_array_function_scalar_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_array_function_scalar_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_array_function_scalar_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — caller.f90 + arrfn.f90 → C++) ──
#    f2c_convert.txt selects caller.f90 + arrfn.f90; driver.f90 stays native.
alforce_add_convert(gap_array_function_scalar_abi driver.f90 caller.f90 arrfn.f90)

# ── 3) C++ executable (driver.f90 + arrfn.f90 native, caller.cpp C++) ─
#    arrfn.f90 is compiled natively even though it is in the convert list,
#    mirroring the production mixed build (MITC4_CARTESIAN_LOCAL_BASIS stays
#    .f90), so caller.cpp links against the Fortran array-function ABI.
set(GENERATED_CPP "${GEN_DIR}/caller.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_array_function_scalar_abi_cpp
    driver.f90 ${GENERATED_CPP} arrfn.f90)
set_target_properties(f2c_gap_array_function_scalar_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_array_function_scalar_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_array_function_scalar_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_array_function_scalar_abi_cpp f2c_gap_array_function_scalar_abi_convert)
add_dependencies(all_cpp f2c_gap_array_function_scalar_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_array_function_scalar_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_array_function_scalar_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_array_function_scalar_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
