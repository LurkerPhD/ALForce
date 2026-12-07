# gap_module_param_cross_module_shape — a module array whose explicit-shape
# extent is a PARAMETER USE-chained from another module.  With both modules in
# the pipeline input (MYSTRAN all-cpp project mode), the converted
# subroutine's stride expression re-emits the chained PARAMETER name bare →
# BUILD_FAIL.
#
# Source: benchmarks/MYSTRAN/Source/EMG/EMG7/ORDER_GAUSS.f90
#   USE SCONTR, ONLY : BLNK_SUB_NAM, FATAL_ERR, MAX_ORDER_GAUSS, MEFE
#   USE MODEL_STUF, ONLY : EMG_IFE, ERR_SUB_NAM, NUM_EMG_FATAL_ERRS
#   EMG_IFE(NUM_EMG_FATAL_ERRS,1) = 1931
# where MODEL_STUF.f03 declares:
#   INTEGER(LONG) :: EMG_IFE(MEFE,MEFEI) = RESHAPE(...)
# with MEFE itself `USE SCONTR, ONLY : MEFE` inside MODEL_STUF (SCONTR:
# `INTEGER(LONG), PARAMETER :: MEFE = 1000`).
# Prod cycle: EMG7/ORDER_GAUSS  Failure: BUILD_FAIL
#   ORDER_GAUSS.cpp:74: error: 'mefe' was not declared in this scope
#     emg_ife[((1 - 1)) * ((1) * (mefe)) + ((F2C_ABI_MODULE(model_stuf,
#     num_emg_fatal_errs) - 1))] = 1931;
#
# Same-module PARAMETER extents fold to literals (the converted mod_arr.cpp
# sizes EMG_IFE as [3 * 2], and the local-array variant of the bug is covered
# by gap_module_param_array_extent); the cross-module USE-chained PARAMETER is
# neither folded nor declared in the consuming unit → bare `mefe`.  Scalar use
# of the chained PARAMETER IS folded in expression contexts (IF (MEFE > 0) →
# `3 > 0`), matching ORDER_GAUSS.cpp folding NUM_EMG_FATAL_ERRS <= MEFE to
# 1000.
#
# mod_cnt.f90 + mod_arr.f90 + sub.f90 are converted to C++ together (modules
# in the pipeline input, mirroring the all-cpp project scan); driver.f90 stays
# native Fortran.
#
# Fortran: PASS (prints PASS)
# alforce: FAIL (build: 'mefe' was not declared)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod_cnt.f90 mod_arr.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_cross_module_shape")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_param_cross_module_shape_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_cross_module_shape_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_param_cross_module_shape_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three → C++) ─────────────
alforce_add_convert(gap_module_param_cross_module_shape mod_cnt.f90 mod_arr.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod_cnt.cpp + mod_arr.cpp + sub.cpp C++) ─
set(GENERATED_CPP
    "${GEN_DIR}/mod_cnt.cpp"
    "${GEN_DIR}/mod_arr.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_cross_module_shape_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_cross_module_shape_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_cross_module_shape_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_cross_module_shape_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_cross_module_shape_cpp f2c_gap_module_param_cross_module_shape_convert)
add_dependencies(all_cpp f2c_gap_module_param_cross_module_shape_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_cross_module_shape"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_cross_module_shape" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_cross_module_shape" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
