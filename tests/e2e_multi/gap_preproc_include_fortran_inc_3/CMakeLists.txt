# gap_preproc_include_fortran_inc_3 — SUBROUTINE-only unit whose trailing
# angle-bracket #include points at a Fortran-syntax .F90.inc living in a
# SEPARATE INCLUDE subdirectory (inc/), not the source file's own directory
# (MYSTRAN pattern: Source/INCLUDE/*_GENERATED.F90.inc, exposed to the
# compiler via include_directories(Source/INCLUDE)).  alforce_pipeline_cmd
# exposes the test dir's inc/ subdirectory to the pipeline via --include-dir
# (mirroring the -I the Fortran compiler receives), so step2_preproc
# resolves the include at preprocessing time and the generated main.cpp is
# a SUBROUTINE-only unit; the Fortran PROGRAM in driver.f90 provides the
# entry point, exactly like the MYSTRAN mixed build links PRINT_BUILD_INFO
# into the binary.
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL

include(../../cmake/alforce_test.cmake)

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
alforce_add_convert(gap_preproc_include_fortran_inc_3 main.F90)

# ── 3) C++ executable — the pipeline receives inc/ via --include-dir
#         (alforce_pipeline_cmd exposes the test dir's inc/ subdirectory),
#         so step2_preproc expands #include <GEN.F90.inc> at preprocessing
#         time and the generated main.cpp is a SUBROUTINE-only unit
#         (PRINT_BUILD_INFO + inlined PRINT_LICENSE) with no entry point.
#         The Fortran PROGRAM in driver.f90 provides the entry (same
#         mixed-link pattern as gap_preproc_include_fortran_inc_2 /
#         gap_alg11 / gap_a42k8), mirroring how MYSTRAN links
#         PRINT_BUILD_INFO into the binary.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_preproc_include_fortran_inc_3_cpp driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_preproc_include_fortran_inc_3_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_preproc_include_fortran_inc_3_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/inc" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_preproc_include_fortran_inc_3_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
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
