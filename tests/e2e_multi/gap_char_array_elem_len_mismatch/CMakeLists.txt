# Multi-file test: gap_char_array_elem_len_mismatch
# A CHARACTER array actual whose element length differs from the dummy's.
#
# The callee must be a SEPARATE file: the dummy's declared element length is
# what the call site copies in and out against (F2018 15.5.2.4), and it is
# only visible across the boundary.

set(FORT_SRCS caller.f callee.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_array_elem_len_mismatch")

add_executable(f2c_gap_char_array_elem_len_mismatch_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_array_elem_len_mismatch_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_char_array_elem_len_mismatch_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/callee.cpp"
            -o "${GEN_DIR}/f2c_gap_char_array_elem_len_mismatch_cpp" -lm
    DEPENDS "${GEN_DIR}/caller.cpp" "${GEN_DIR}/callee.cpp"
            ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_char_array_elem_len_mismatch")
add_custom_target(f2c_gap_char_array_elem_len_mismatch_cpp DEPENDS "${GEN_DIR}/f2c_gap_char_array_elem_len_mismatch_cpp")

add_dependencies(all_fortran f2c_gap_char_array_elem_len_mismatch_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_char_array_elem_len_mismatch_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_char_array_elem_len_mismatch caller.f callee.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_array_elem_len_mismatch"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_array_elem_len_mismatch" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_array_elem_len_mismatch" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
