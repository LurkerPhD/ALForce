# gap_preproc_include_buildtime_inc_variant — discriminating variant of
# gap_preproc_include_buildtime_inc: the unresolvable buildtime-generated
# angle-bracket #include sits BETWEEN two SUBROUTINEs (not at file end) and
# uses a different file name / directory (OTHERGEN.inc in incgen/, not
# GEN.F90.inc in geninc/).  Any proxy fix — "drop only a trailing
# #include", "special-case GEN.F90.inc / geninc/" — passes the base case
# but fails here: the directive passes through into the generated main.cpp,
# and g++ (whose include path exposes incgen/) expands the Fortran-syntax
# OTHERGEN.inc → CPP_BUILD_FAIL.  The root-cause fix (drop ANY include
# directive that cannot be resolved at conversion time, regardless of
# position or name) must pass both.
#
# Unlike the base case, the C++ target does NOT compile the .inc as a
# Fortran source: the Fortran reference build expands OTHERGEN.inc itself
# (gfortran/ifort preprocess .F90), and the converted main.cpp never
# references PRINT_OTHER (FIRST_PART/SECOND_PART don't call it), so
# driver.f90 + main.cpp suffice — no gfortran-only "-x f95" COMPILE_FLAGS,
# identical wiring across gfortran and ifort.
#
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.F90 driver.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_preproc_include_buildtime_inc_variant")

# ── 1) Fortran executable — gfortran/ifort preprocess .F90 and expand the
#         angle-bracket #include via -I incgen/ (MYSTRAN's
#         include_directories(Source/INCLUDE) exposes the configure-time
#         *_GENERATED.F90.inc files the same way).
add_executable(f2c_gap_preproc_include_buildtime_inc_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_preproc_include_buildtime_inc_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_preproc_include_buildtime_inc_variant_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/incgen")
add_dependencies(all_fortran f2c_gap_preproc_include_buildtime_inc_variant_${FC_COMPILER})

# ── 2) Convert target (only main.F90) ──────────────────────────
deepf2c_add_convert(gap_preproc_include_buildtime_inc_variant main.F90)

# ── 3) C++ executable — the pipeline does NOT receive incgen/ via
#         --include-dir, so step2_preproc cannot resolve the directive and
#         must DROP it (it never reaches the generated C++).  main.cpp is
#         then a SUBROUTINE-only unit (FIRST_PART + SECOND_PART) with no
#         entry point, so the target mixed-links driver.f90 (PROGRAM
#         entry).  incgen/ stays on the C++ include path so a pass-through
#         directive (proxy fix) makes g++ expand the Fortran-syntax
#         OTHERGEN.inc and fail — the discriminating failure.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_preproc_include_buildtime_inc_variant_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_preproc_include_buildtime_inc_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_preproc_include_buildtime_inc_variant_cpp PRIVATE
    "${GEN_DIR}" "${CMAKE_CURRENT_SOURCE_DIR}/incgen" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_preproc_include_buildtime_inc_variant_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_preproc_include_buildtime_inc_variant_cpp f2c_gap_preproc_include_buildtime_inc_variant_convert)
add_dependencies(all_cpp f2c_gap_preproc_include_buildtime_inc_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_preproc_include_buildtime_inc_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_preproc_include_buildtime_inc_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_preproc_include_buildtime_inc_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
