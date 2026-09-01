# gap_buildinfo_inc_symbol_dropped — a .F90 unit whose trailing angle-bracket
# #include <BUILD_INFO.F90.inc> defines the SUBROUTINEs that the unit's own
# code CALLs (PRINT_BUILD_CONSTANTS / PRINT_STATIC_LIB_LIST /
# PRINT_ALL_LICENSES).  The .inc lives in geninc/ (off the pipeline
# --include-dir list — in MYSTRAN it is CMake-generated at configure time,
# i.e. it does not even exist when deepf2c runs), so step2_preproc cannot
# resolve the directive and DROPS it.  The definitions of the called symbols
# vanish with it: the generated main.cpp references
# print_build_constants_ / print_static_lib_list_ / print_all_licenses_
# but no translation unit defines them, and the mixed link fails with
#   undefined reference to `print_build_constants_' ...
# exactly as MYSTRAN PRINT_BUILD_INFO (bisect_logs/010.log).
#
# Differs from gap_preproc_include_buildtime_inc (whose C++ target
# mixed-links the .inc's Fortran copy, so the failure there is a g++ syntax
# error on a passthrough #include): here the included subroutines are called
# by the file's OWN code, so dropping the directive silently deletes
# definitions that stay referenced.
#
# Source: benchmarks/MYSTRAN/Source/MAIN/PRINT_BUILD_INFO.F90
# Prod cycle: MAIN/PRINT_BUILD_INFO  Failure: BUILD_FAIL
#
# deepf2c:   FAIL (link: undefined reference to print_build_constants_ etc.)
# Fortran:   PASS (prints build info, licenses, PASS)

include(../../cmake/deepf2c_test.cmake)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_buildinfo_inc_symbol_dropped")

# ── 1) Fortran reference executable — gfortran preprocesses main.F90 and
#         expands the angle-bracket #include via -I geninc/ (MYSTRAN's
#         include_directories(Source/INCLUDE) pattern).  driver.f90 provides
#         the PROGRAM entry point.
add_executable(f2c_gap_buildinfo_inc_symbol_dropped_${FC_COMPILER}
    main.F90 driver.f90)
set_target_properties(f2c_gap_buildinfo_inc_symbol_dropped_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_buildinfo_inc_symbol_dropped_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/geninc")
add_dependencies(all_fortran f2c_gap_buildinfo_inc_symbol_dropped_${FC_COMPILER})

# ── 2) Convert target (only main.F90) ──────────────────────────
deepf2c_add_convert(gap_buildinfo_inc_symbol_dropped main.F90)

# ── 3) C++ executable — the pipeline cannot resolve
#         #include <BUILD_INFO.F90.inc> at conversion time (geninc/ is NOT
#         exposed via --include-dir), the directive is DROPPED, and the
#         definitions of the three called subroutines disappear with it.
#         The C++ target deliberately does NOT compile the .inc's Fortran
#         copy (that would defeat the reproduction) — the only sources are
#         driver.f90 and main.cpp, so the link fails with undefined
#         reference to print_build_constants_ / print_static_lib_list_ /
#         print_all_licenses_ — the MYSTRAN BUILD_FAIL.
#
#         NB: geninc/ is intentionally NOT on the C++ target's include path
#         either — a passthrough #include must not be silently papered over
#         by letting g++ find the Fortran-syntax .inc.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_buildinfo_inc_symbol_dropped_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_buildinfo_inc_symbol_dropped_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_buildinfo_inc_symbol_dropped_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_buildinfo_inc_symbol_dropped_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_buildinfo_inc_symbol_dropped_cpp
    f2c_gap_buildinfo_inc_symbol_dropped_convert)
add_dependencies(all_cpp f2c_gap_buildinfo_inc_symbol_dropped_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_buildinfo_inc_symbol_dropped"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_buildinfo_inc_symbol_dropped" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_buildinfo_inc_symbol_dropped" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
