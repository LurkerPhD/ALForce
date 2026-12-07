# Multi-file test: external_disnan_reaches_the_top_level_proc
#
# One name, two definers, two symbols: `disnan.f` defines the TOP-LEVEL
# `LOGICAL FUNCTION DISNAN` (link name `disnan_`), while module `LA_XISNAN`
# contains a same-named subprogram (`__la_xisnan_MOD_disnan`).  A caller that
# writes `EXTERNAL DISNAN` and does NOT `use LA_XISNAN` wants the former, so
# it must include the header that declares `disnan_` -- including the module
# header instead is the corpus's `'disnan_' was not declared in this scope`.
#
# `pdrive.f` calls CALLER, so the claim is compiled AND run.
#
# Migrated from tests/unit/test_name_may_have_several_definers.py
# (2026-10-11); the text half lives in
# tests/codegen_check_multi/external_name_gets_the_external_header.

set(FORT_SRCS disnan.f la_xisnan.F90 caller.f pdrive.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/external_disnan_reaches_the_top_level_proc")

add_executable(f2c_external_disnan_reaches_the_top_level_proc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_external_disnan_reaches_the_top_level_proc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_external_disnan_reaches_the_top_level_proc_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/disnan.cpp" "${GEN_DIR}/la_xisnan.cpp"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/pdrive.cpp"
            -o "${GEN_DIR}/f2c_external_disnan_reaches_the_top_level_proc_cpp" -lm
    DEPENDS "${GEN_DIR}/disnan.cpp" "${GEN_DIR}/la_xisnan.cpp"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/pdrive.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] external_disnan_reaches_the_top_level_proc")
add_custom_target(f2c_external_disnan_reaches_the_top_level_proc_cpp
    DEPENDS "${GEN_DIR}/f2c_external_disnan_reaches_the_top_level_proc_cpp")

add_dependencies(all_fortran f2c_external_disnan_reaches_the_top_level_proc_${FC_COMPILER})
add_dependencies(all_cpp     f2c_external_disnan_reaches_the_top_level_proc_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(external_disnan_reaches_the_top_level_proc disnan.f la_xisnan.F90 caller.f pdrive.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "external_disnan_reaches_the_top_level_proc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "external_disnan_reaches_the_top_level_proc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("external_disnan_reaches_the_top_level_proc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
