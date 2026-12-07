# Multi-file test: external_attribute_declares_the_name
# `LOGICAL, EXTERNAL :: SISNANY` must declare the name exactly as the
# EXTERNAL statement does, so the call reaches the TOP-LEVEL procedure --
# not the module procedure that shares its name.  Three files: the caller
# with the ATTRIBUTE spelling, the colliding module, and the top-level
# function.  The two same-named procedures return OPPOSITE values, so a
# wrong binding is a flipped T/F here rather than a text-only claim; and a
# binding to an undeclared mangled name is a build failure.

set(FORT_SRCS attr.f laxisnany.f90 sisnany.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/external_attribute_declares_the_name")

add_executable(f2c_external_attribute_declares_the_name_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_external_attribute_declares_the_name_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_external_attribute_declares_the_name_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/attr.cpp" "${GEN_DIR}/laxisnany.cpp" "${GEN_DIR}/sisnany.cpp"
            -o "${GEN_DIR}/f2c_external_attribute_declares_the_name_cpp" -lm
    DEPENDS "${GEN_DIR}/attr.cpp" "${GEN_DIR}/laxisnany.cpp" "${GEN_DIR}/sisnany.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] external_attribute_declares_the_name")
add_custom_target(f2c_external_attribute_declares_the_name_cpp
    DEPENDS "${GEN_DIR}/f2c_external_attribute_declares_the_name_cpp")

add_dependencies(all_fortran f2c_external_attribute_declares_the_name_${FC_COMPILER})
add_dependencies(all_cpp     f2c_external_attribute_declares_the_name_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(external_attribute_declares_the_name attr.f laxisnany.f90 sisnany.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "external_attribute_declares_the_name"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "external_attribute_declares_the_name" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("external_attribute_declares_the_name" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
