# Multi-file test: cmplx_kind_selector_picks_result_kind
# `CMPLX(x, y, KIND=wp)` must give a double complex -- the KIND selector
# decides the result kind, and losing it silently makes the result single
# precision.  Five subroutines, one per spelling (keyword / positional /
# single-operand / DCMPLX / no KIND), each called from the same driver so
# the five answers sit side by side.

set(FORT_SRCS p.f tck.f tcp.f tco.f tcd.f tcn.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/cmplx_kind_selector_picks_result_kind")

add_executable(f2c_cmplx_kind_selector_picks_result_kind_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_cmplx_kind_selector_picks_result_kind_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_cmplx_kind_selector_picks_result_kind_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/tck.cpp" "${GEN_DIR}/tcp.cpp"
            "${GEN_DIR}/tco.cpp" "${GEN_DIR}/tcd.cpp" "${GEN_DIR}/tcn.cpp"
            -o "${GEN_DIR}/f2c_cmplx_kind_selector_picks_result_kind_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/tck.cpp" "${GEN_DIR}/tcp.cpp"
            "${GEN_DIR}/tco.cpp" "${GEN_DIR}/tcd.cpp" "${GEN_DIR}/tcn.cpp"
            ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] cmplx_kind_selector_picks_result_kind")
add_custom_target(f2c_cmplx_kind_selector_picks_result_kind_cpp
    DEPENDS "${GEN_DIR}/f2c_cmplx_kind_selector_picks_result_kind_cpp")

add_dependencies(all_fortran f2c_cmplx_kind_selector_picks_result_kind_${FC_COMPILER})
add_dependencies(all_cpp     f2c_cmplx_kind_selector_picks_result_kind_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(cmplx_kind_selector_picks_result_kind p.f tck.f tcp.f tco.f tcd.f tcn.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "cmplx_kind_selector_picks_result_kind"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "cmplx_kind_selector_picks_result_kind" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("cmplx_kind_selector_picks_result_kind" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
