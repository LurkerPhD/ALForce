# Multi-file test: external_attribute_on_a_real_function
# `REAL, EXTERNAL :: SFUNCY` must not cost the name its declared REAL return
# type.  Two files so the call crosses a translation unit: an EXTERNAL
# declaration that lost its type would still compile in one unit and only
# show up as a wrong value here.

set(FORT_SRCS ratt.f sfuncy.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/external_attribute_on_a_real_function")

add_executable(f2c_external_attribute_on_a_real_function_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_external_attribute_on_a_real_function_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_external_attribute_on_a_real_function_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/ratt.cpp" "${GEN_DIR}/sfuncy.cpp"
            -o "${GEN_DIR}/f2c_external_attribute_on_a_real_function_cpp" -lm
    DEPENDS "${GEN_DIR}/ratt.cpp" "${GEN_DIR}/sfuncy.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] external_attribute_on_a_real_function")
add_custom_target(f2c_external_attribute_on_a_real_function_cpp
    DEPENDS "${GEN_DIR}/f2c_external_attribute_on_a_real_function_cpp")

add_dependencies(all_fortran f2c_external_attribute_on_a_real_function_${FC_COMPILER})
add_dependencies(all_cpp     f2c_external_attribute_on_a_real_function_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(external_attribute_on_a_real_function ratt.f sfuncy.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "external_attribute_on_a_real_function"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "external_attribute_on_a_real_function" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("external_attribute_on_a_real_function" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
