# gap_module_param_array_value_ref — USE ... ONLY imported module PARAMETER
# ARRAY referenced as a value (SSV(LL), HHV(LL)).  With the defining module in
# the pipeline input (MYSTRAN all-cpp project mode, where CONSTANTS_GAUSS is
# part of the project scan), alforce neither inlines the constant array nor
# emits a binding/extern declaration for it — the generated C++ uses the bare
# identifier → BUILD_FAIL.
#
# Source: benchmarks/MYSTRAN/Source/EMG/EMG7/ORDER_GAUSS.f90
#   USE CONSTANTS_GAUSS, ONLY : HHV, SSV
#   SSS(JJ) = SSV(LL-1)
#   HHH(JJ) = HHV(LL-1)
#   SSS(MM) =  SSV(LL)
#   HHH(MM) =  HHV(LL)
# Prod cycle: EMG7/ORDER_GAUSS  Failure: BUILD_FAIL
#   ORDER_GAUSS.cpp:52: error: 'ssv' was not declared in this scope; did you mean 'sss'?
#   ORDER_GAUSS.cpp:53: error: 'hhv' was not declared in this scope; did you mean 'hhh'?
#
# When the defining module is NOT in the pipeline input, alforce emits a
# mangled F2C_ABI_MODULE(...) extern that links against the Fortran-side
# read-only PARAMETER storage (gfortran materializes module PARAMETER arrays
# in .rodata) — that path works.  With the module in the input (as in the
# MYSTRAN all-cpp project run), the PARAMETER array is emitted bare with no
# declaration anywhere (the converted module .cpp holds no storage for it:
# mod_gauss_const.cpp contains no `ssv`/`hhv` definition at all).
#
# mod_gauss_const.f90 + sub.f90 are converted to C++ together (module in the
# pipeline input, mirroring the all-cpp project scan); driver.f90 stays native
# Fortran.
#
# Fortran: PASS (prints SSS/HHH rows; SSS(1)=SSV(3)=0.0, HHH(1)=HHV(3)=0.888888888888889)
# alforce: FAIL (build: 'ssv'/'hhv' was not declared)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod_gauss_const.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_array_value_ref")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_param_array_value_ref_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_array_value_ref_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_param_array_value_ref_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod_gauss_const.f90 + sub.f90 → C++) ──
alforce_add_convert(gap_module_param_array_value_ref mod_gauss_const.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod_gauss_const.cpp + sub.cpp C++) ─
set(GENERATED_CPP
    "${GEN_DIR}/mod_gauss_const.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_array_value_ref_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_array_value_ref_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_array_value_ref_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_array_value_ref_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_array_value_ref_cpp f2c_gap_module_param_array_value_ref_convert)
add_dependencies(all_cpp f2c_gap_module_param_array_value_ref_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_array_value_ref"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_array_value_ref" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_array_value_ref" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
