# Multi-file test: external_declaration_reaches_the_top_level_proc
#
# `EXTERNAL SISNANX` (the STATEMENT spelling, which is what LAPACK's
# `sgebal.f` writes) must declare the name so the call reaches the TOP-LEVEL
# procedure -- not the module procedure in `laxisnanx.f90` that shares its
# name.  The two same-named procedures return OPPOSITE values, so a wrong
# binding is a flipped T/F in the diff rather than a text-only claim; and a
# binding to the module's mangled symbol (which this caller never asked for)
# is a build failure.
#
# Migrated from tests/unit/test_external_beats_module_proc.py (2026-10-11);
# the text half lives in
# tests/codegen_check_multi/external_declaration_beats_a_module_procedure.

set(FORT_SRCS caller.f laxisnanx.f90 sisnanx.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/external_declaration_reaches_the_top_level_proc")

add_executable(f2c_external_declaration_reaches_the_top_level_proc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_external_declaration_reaches_the_top_level_proc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_external_declaration_reaches_the_top_level_proc_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp" "${GEN_DIR}/sisnanx.cpp"
            -o "${GEN_DIR}/f2c_external_declaration_reaches_the_top_level_proc_cpp" -lm
    DEPENDS "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp" "${GEN_DIR}/sisnanx.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] external_declaration_reaches_the_top_level_proc")
add_custom_target(f2c_external_declaration_reaches_the_top_level_proc_cpp
    DEPENDS "${GEN_DIR}/f2c_external_declaration_reaches_the_top_level_proc_cpp")

add_dependencies(all_fortran f2c_external_declaration_reaches_the_top_level_proc_${FC_COMPILER})
add_dependencies(all_cpp     f2c_external_declaration_reaches_the_top_level_proc_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(external_declaration_reaches_the_top_level_proc caller.f laxisnanx.f90 sisnanx.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "external_declaration_reaches_the_top_level_proc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "external_declaration_reaches_the_top_level_proc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("external_declaration_reaches_the_top_level_proc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
