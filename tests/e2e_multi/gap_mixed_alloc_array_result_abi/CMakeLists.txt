# gap_mixed_alloc_array_result_abi — converted C++ caller vs native-Fortran
# function returning `real(8), allocatable :: res(:,:)`.
#
# Source: benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/main.F90
#         (calls dftbp_solvation_fieldscaling::scaledSoluteDipole_2 in
#          src/dftbp/solvation/fieldscaling.F90 right after
#          dftbp_derivs_numderivs2::getDerivMatrixPtr in numderivs2.F90)
# Prod cycle: src/dftbp/dftbplus/main.f90 (bisect_logs/093.log)
#             FAIL app/dftb+/derivatives/C6H6_Raman (Mismatch in autotest.tag
#             hessian_numerical[0..113]: entries 0..107 overwritten with
#             pDipDerivMatrix, entry 109 = 0x2521 glibc malloc chunk header,
#             entries 110..113 = arena/heap pointers, while hessian.out
#             written before scaledSoluteDipole_2 matched origin_release).
# Root cause: _op_plan_state.py maps allocatable array function results to
#             ResultKind.VALUE; fieldscaling.h declares scaledsolutedipole_2
#             as returning f2c::array<f2c_r8, 2, f2c::abi> by value (sret).
#             C++ leaves the sret slot uninitialized before calling native
#             gfortran, which reads sret->data and calls realloc() on it.
#             In main.cpp, GCC reused the dead stack slot from
#             f2c::ptr_array_dummy_arg<f2c_r8, 2> holding forceDerivs, so
#             scaledsolutedipole_2 called realloc(forceDerivs, 864) in place.
#
# Fortran:   PASS (all 4 configs; prints PASS)
# alforce:   FAIL (uninitialized sret descriptor passed to native Fortran)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 native_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_alloc_array_result_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_alloc_array_result_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_alloc_array_result_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_alloc_array_result_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + native_mod.f90) ──
alforce_add_convert(gap_mixed_alloc_array_result_abi ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + native_mod.f90 native Fortran, consumer.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_alloc_array_result_abi_cpp
    driver.f90 ${GENERATED_CPP} native_mod.f90)
set_target_properties(f2c_gap_mixed_alloc_array_result_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_alloc_array_result_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_alloc_array_result_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_alloc_array_result_abi_cpp f2c_gap_mixed_alloc_array_result_abi_convert)
add_dependencies(all_cpp f2c_gap_mixed_alloc_array_result_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_alloc_array_result_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_alloc_array_result_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_alloc_array_result_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
