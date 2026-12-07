# gap_preproc_include_fortran_inc_2 — SUBROUTINE-only unit whose trailing
# angle-bracket #include of a Fortran-syntax .inc passes through into the
# generated C++ (the pipeline cannot resolve it: angle brackets don't
# search the source dir and the test dir is not on --include-dir).  g++
# then compiles GEN.inc's Fortran syntax and fails with
# "empty character constant" (WRITE(IUNIT,'(A)') ''), reproducing the
# MYSTRAN PRINT_BUILD_INFO BUILD_FAIL.
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.F90 driver.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_preproc_include_fortran_inc_2")

# ── 1) Fortran executable — gfortran preprocesses .F90 and expands the
#         #include; -I <source dir> resolves the angle-bracket form.
#         driver.f90 provides the PROGRAM entry point for the
#         SUBROUTINE-only main.F90 (MYSTRAN links PRINT_BUILD_INFO into
#         the binary the same way).
add_executable(f2c_gap_preproc_include_fortran_inc_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_preproc_include_fortran_inc_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_fortran_inc_2_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}")
add_dependencies(all_fortran f2c_gap_preproc_include_fortran_inc_2_${FC_COMPILER})

# ── 2) Convert target (only main.F90) ──────────────────────────
alforce_add_convert(gap_preproc_include_fortran_inc_2 main.F90)

# ── 3) C++ executable — the pipeline now expands the angle-bracket
#         #include <GEN.inc> in the preprocessor stage, so the generated
#         main.cpp is a SUBROUTINE-only unit with no entry point.  The
#         Fortran PROGRAM in driver.f90 provides the entry (same mixed-link
#         pattern as gap_pexit / gap_alg11), mirroring how MYSTRAN links
#         PRINT_BUILD_INFO into the binary.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_preproc_include_fortran_inc_2_cpp driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_preproc_include_fortran_inc_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_preproc_include_fortran_inc_2_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_preproc_include_fortran_inc_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_preproc_include_fortran_inc_2_cpp f2c_gap_preproc_include_fortran_inc_2_convert)
add_dependencies(all_cpp f2c_gap_preproc_include_fortran_inc_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_preproc_include_fortran_inc_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_preproc_include_fortran_inc_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_preproc_include_fortran_inc_2" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
