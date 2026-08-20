# gap_preproc_include_fortran_inc_3 — SUBROUTINE-only unit whose trailing
# angle-bracket #include points at a Fortran-syntax .F90.inc living in a
# SEPARATE INCLUDE subdirectory (inc/), not the source file's own directory
# (MYSTRAN pattern: Source/INCLUDE/*_GENERATED.F90.inc, exposed to the
# compiler via include_directories(Source/INCLUDE)).  step2_preproc's
# source-dir fallback (gap_preproc_include_fortran_inc_2 fix) does not
# resolve it, so the directive passes through into the generated C++
# verbatim; g++ then compiles GEN.F90.inc's Fortran syntax and fails with
# "empty character constant" (WRITE(IUNIT,'(A)') ''), reproducing the
# MYSTRAN PRINT_BUILD_INFO BUILD_FAIL.
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.F90 driver.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_preproc_include_fortran_inc_3")

# ── 1) Fortran executable — gfortran preprocesses .F90 and expands the
#         angle-bracket #include via -I <inc/> subdirectory (the same way
#         MYSTRAN's include_directories(Source/INCLUDE) exposes the
#         *_GENERATED.F90.inc files).  driver.f90 provides the PROGRAM
#         entry point for the SUBROUTINE-only main.F90.
add_executable(f2c_gap_preproc_include_fortran_inc_3_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_preproc_include_fortran_inc_3_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_fortran_inc_3_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/inc")
add_dependencies(all_fortran f2c_gap_preproc_include_fortran_inc_3_${FC_COMPILER})

# ── 2) Convert target (only main.F90) ──────────────────────────
deepf2c_add_convert(gap_preproc_include_fortran_inc_3 main.F90)

# ── 3) C++ executable — the pipeline cannot resolve #include <GEN.F90.inc>
#         (it lives in inc/, off the source dir and --include-dir), so the
#         generated main.cpp keeps the directive verbatim inside an implicit
#         MAIN__ unit and compiles it with g++.  -I <inc/> lets g++ really
#         read GEN.F90.inc, whose Fortran syntax (WRITE(IUNIT,'(A)') '')
#         fails with "empty character constant" — the MYSTRAN BUILD_FAIL.
#         The generated cpp is self-contained (implicit MAIN__ + weak main),
#         so driver.f90 is NOT linked in (it would duplicate MAIN__).
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_preproc_include_fortran_inc_3_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_preproc_include_fortran_inc_3_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_fortran_inc_3_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/inc" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_preproc_include_fortran_inc_3_cpp PRIVATE m)
add_dependencies(f2c_gap_preproc_include_fortran_inc_3_cpp f2c_gap_preproc_include_fortran_inc_3_convert)
add_dependencies(all_cpp f2c_gap_preproc_include_fortran_inc_3_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_preproc_include_fortran_inc_3"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_preproc_include_fortran_inc_3" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_preproc_include_fortran_inc_3" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
