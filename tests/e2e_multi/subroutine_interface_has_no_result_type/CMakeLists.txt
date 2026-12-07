# Multi-file test: subroutine_interface_has_no_result_type
# `PROCEDURE` 指向 SUBROUTINE 接口时没有返回类型 —— 新分支不许把它弄崩。
#
# Three files: the callee (tryit.f), the procedure whose result type comes
# from the interface (sel.f), and the driver.  They must be apart -- a
# wrong result TYPE is a value/ABI defect (LOGICAL returns in EAX, read as
# float from XMM0 gives garbage), so it needs the call to cross a boundary.

set(FORT_SRCS p.f tryit.f cb.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/subroutine_interface_has_no_result_type")

add_executable(f2c_subroutine_interface_has_no_result_type_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_subroutine_interface_has_no_result_type_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_subroutine_interface_has_no_result_type_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/cb.cpp"
            -o "${GEN_DIR}/f2c_subroutine_interface_has_no_result_type_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/cb.cpp"
            ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] subroutine_interface_has_no_result_type")
add_custom_target(f2c_subroutine_interface_has_no_result_type_cpp DEPENDS "${GEN_DIR}/f2c_subroutine_interface_has_no_result_type_cpp")

add_dependencies(all_fortran f2c_subroutine_interface_has_no_result_type_${FC_COMPILER})
add_dependencies(all_cpp     f2c_subroutine_interface_has_no_result_type_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(subroutine_interface_has_no_result_type p.f tryit.f cb.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "subroutine_interface_has_no_result_type"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "subroutine_interface_has_no_result_type" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("subroutine_interface_has_no_result_type" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
