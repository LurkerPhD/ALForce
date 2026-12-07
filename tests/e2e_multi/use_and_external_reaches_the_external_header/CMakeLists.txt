# Multi-file test: use_and_external_reaches_the_external_header
#
# One name, two definers, two symbols: `sisnanx.f` defines the TOP-LEVEL
# `LOGICAL FUNCTION SISNANX` (link name `sisnanx_`), while module `LA_XISNANX`
# contains a same-named subprogram (`__la_xisnanx_MOD_sisnanx`).  A caller that
# writes `EXTERNAL SISNANX` wants the former, so it must include the header
# that declares `sisnanx_`.
#
# THE DISCRIMINATOR: this caller ALSO `USE`s the module (for LA_ISNAN).  A
# translation unit that only `EXTERNAL`s the name picks the right header
# (tests/e2e_multi/external_disnan_reaches_the_top_level_proc, which is the
# no-USE half); adding the `USE` makes the include selection choose the
# module header `laxisnanx.h` — which declares the mangled module symbol, not
# `sisnanx_` — while the call is still emitted as `F2C_ABI_PROC(sisnanx)`, the
# corpus's `error: 'sisnanx_' was not declared in this scope`.
#
# `PCALLER` prints the result of both calls (top-level .FALSE. vs module
# .TRUE.), so the claim is compiled AND run.

set(FORT_SRCS caller.f laxisnanx.f90 sisnanx.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/use_and_external_reaches_the_external_header")

add_executable(f2c_use_and_external_reaches_the_external_header_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_use_and_external_reaches_the_external_header_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_use_and_external_reaches_the_external_header_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp"
            "${GEN_DIR}/sisnanx.cpp"
            -o "${GEN_DIR}/f2c_use_and_external_reaches_the_external_header_cpp" -lm
    DEPENDS "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp"
            "${GEN_DIR}/sisnanx.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] use_and_external_reaches_the_external_header")
add_custom_target(f2c_use_and_external_reaches_the_external_header_cpp
    DEPENDS "${GEN_DIR}/f2c_use_and_external_reaches_the_external_header_cpp")

add_dependencies(all_fortran f2c_use_and_external_reaches_the_external_header_${FC_COMPILER})
add_dependencies(all_cpp     f2c_use_and_external_reaches_the_external_header_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(use_and_external_reaches_the_external_header caller.f laxisnanx.f90 sisnanx.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "use_and_external_reaches_the_external_header"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "use_and_external_reaches_the_external_header" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("use_and_external_reaches_the_external_header" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
