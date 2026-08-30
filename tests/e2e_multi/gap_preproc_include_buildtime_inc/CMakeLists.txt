# gap_preproc_include_buildtime_inc — SUBROUTINE-only unit whose trailing
# angle-bracket #include points at a Fortran-syntax .F90.inc living in a
# SEPARATE geninc/ subdirectory (MYSTRAN pattern: CMake generates
# Source/INCLUDE/*_GENERATED.F90.inc at configure time — AFTER deepf2c
# converted the .F90 — and the compiler sees them via
# include_directories(Source/INCLUDE)).  Unlike gap_preproc_include_fortran_inc_3,
# deepf2c_pipeline_cmd does NOT expose geninc/ via --include-dir (it only
# auto-exposes include/ and inc/), so step2_preproc cannot resolve
# #include <GEN.F90.inc> at preprocessing time and the directive passes
# through into the generated main.cpp verbatim.  g++ then reads
# geninc/GEN.F90.inc (exposed to the C++ target below) and fails on the
# Fortran syntax (WRITE(IUNIT,'(A)') '' → "empty character constant"),
# reproducing the MYSTRAN PRINT_BUILD_INFO BUILD_FAIL.
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL (bisect_logs/026.log)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.F90 driver.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_preproc_include_buildtime_inc")

# ── 1) Fortran executable — gfortran preprocesses .F90 and expands the
#         angle-bracket #include via -I geninc/ (the same way MYSTRAN's
#         include_directories(Source/INCLUDE) exposes the configure-time
#         *_GENERATED.F90.inc files).  driver.f90 provides the PROGRAM
#         entry point for the SUBROUTINE-only main.F90.
add_executable(f2c_gap_preproc_include_buildtime_inc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_preproc_include_buildtime_inc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_buildtime_inc_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/geninc")
add_dependencies(all_fortran f2c_gap_preproc_include_buildtime_inc_${FC_COMPILER})

# ── 2) Convert target (only main.F90) ──────────────────────────
deepf2c_add_convert(gap_preproc_include_buildtime_inc main.F90)

# ── 3) C++ executable — the pipeline does NOT receive geninc/ via
#         --include-dir (deepf2c_pipeline_cmd auto-exposes only include/
#         and inc/), so step2_preproc cannot resolve #include <GEN.F90.inc>
#         at preprocessing time — in MYSTRAN the .inc does not even exist
#         yet, CMake generates it at configure time after the conversion
#         ran — and the directive passes through into the generated
#         main.cpp verbatim (an implicit MAIN__ unit).  g++ then reads
#         geninc/GEN.F90.inc (exposed via -I below) and fails on its
#         Fortran syntax, reproducing the MYSTRAN BUILD_FAIL.
#
#         Once the transpiler learns to drop the unresolvable directive,
#         main.cpp becomes a SUBROUTINE-only unit (print_build_info + an
#         extern call to print_license) with no entry point — exactly the
#         ideal-fix shape verified in the gap report.  The C++ target
#         therefore mixed-links driver.f90 (PROGRAM entry) and
#         geninc/GEN.F90.inc (Fortran PRINT_LICENSE implementation), the
#         same pattern as gap_preproc_include_fortran_inc_3 / _2.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
# NB: GEN.F90.inc is a Fortran source to CMake, but the .inc extension is
# not in the Fortran source-extension registry, so gfortran treats it as a
# linker input unless -x f95 is passed — otherwise the CMake ninja Fortran
# dependency scan produces no preprocessed output and fails.  The "-x f95"
# COMPILE_FLAGS fix is gfortran-only though: -x is an ifort
# instruction-set option, so ifort reads the bare "f95" as an input file
# ("error #10236: File not found: 'f95'") and the C++ target cannot build
# under ifort no matter what src/ does.  Instead copy the .inc to a .f90
# name at configure time: both compilers recognize the .f90 extension and
# the compiled content is byte-identical (COPYONLY — no variable
# substitution).  The C++ target still exposes geninc/ via -I, so a
# pass-through #include in main.cpp makes g++ read the ORIGINAL
# Fortran-syntax .inc and fail — the intended BUILD_FAIL reproduction is
# untouched.
file(MAKE_DIRECTORY "${GEN_DIR}")
set(GEN_INC_F90 "${GEN_DIR}/GEN.F90.f90")
# Generate the .f90 as a ninja build product (not a configure-time
# configure_file).  configure_file only runs when cmake configure runs,
# which the test runner skips when the build-dir fingerprint matches —
# if the file was ever deleted (partial purge), ninja then failed the
# WHOLE build with "missing and no known rule to make it".  A custom
# command makes the file self-healing: ninja regenerates it on demand.
set_source_files_properties(${GEN_INC_F90} PROPERTIES GENERATED TRUE)
add_custom_command(
    OUTPUT "${GEN_INC_F90}"
    COMMAND ${CMAKE_COMMAND} -E copy_if_different
        "${CMAKE_CURRENT_SOURCE_DIR}/geninc/GEN.F90.inc" "${GEN_INC_F90}"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/geninc/GEN.F90.inc"
    COMMENT "Generating GEN.F90.f90 (gap_preproc_include_buildtime_inc)")
add_custom_target(gap_preproc_include_buildtime_inc_gen
    DEPENDS "${GEN_INC_F90}")
add_executable(f2c_gap_preproc_include_buildtime_inc_cpp
    driver.f90 ${GENERATED_CPP} ${GEN_INC_F90})
set_target_properties(f2c_gap_preproc_include_buildtime_inc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_preproc_include_buildtime_inc_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/geninc" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_preproc_include_buildtime_inc_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_preproc_include_buildtime_inc_cpp f2c_gap_preproc_include_buildtime_inc_convert)
add_dependencies(f2c_gap_preproc_include_buildtime_inc_cpp gap_preproc_include_buildtime_inc_gen)
add_dependencies(all_cpp f2c_gap_preproc_include_buildtime_inc_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_preproc_include_buildtime_inc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_preproc_include_buildtime_inc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_preproc_include_buildtime_inc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
