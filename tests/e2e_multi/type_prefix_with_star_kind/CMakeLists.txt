# Multi-file test: type_prefix_with_star_kind
# 类型前缀带 `*N` (`LOGICAL*4 FUNCTION`) 也要取出 `LOGICAL`。
#
# Three files: the callee (tryit.f), the procedure whose result type comes
# from the interface (sel.f), and the driver.  They must be apart -- a
# wrong result TYPE is a value/ABI defect (LOGICAL returns in EAX, read as
# float from XMM0 gives garbage), so it needs the call to cross a boundary.

set(FORT_SRCS p.f tryit.f sel.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/type_prefix_with_star_kind")

add_executable(f2c_type_prefix_with_star_kind_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_type_prefix_with_star_kind_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_type_prefix_with_star_kind_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/sel.cpp"
            -o "${GEN_DIR}/f2c_type_prefix_with_star_kind_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/sel.cpp"
            ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] type_prefix_with_star_kind")
add_custom_target(f2c_type_prefix_with_star_kind_cpp DEPENDS "${GEN_DIR}/f2c_type_prefix_with_star_kind_cpp")

add_dependencies(all_fortran f2c_type_prefix_with_star_kind_${FC_COMPILER})
add_dependencies(all_cpp     f2c_type_prefix_with_star_kind_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(type_prefix_with_star_kind p.f tryit.f sel.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "type_prefix_with_star_kind"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "type_prefix_with_star_kind" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("type_prefix_with_star_kind" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
