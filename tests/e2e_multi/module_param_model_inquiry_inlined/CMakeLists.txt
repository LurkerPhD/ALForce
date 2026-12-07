# Multi-file test: module_param_model_inquiry_inlined
# A USE-rename alias must resolve to the entity it renames, and a module
# PARAMETER has no storage, so it must be inlined -- emitting the module's
# own name (`zzero`) is undeclared and does not compile.  Three files: the
# module, the unit that renames through ONLY, and a driver that calls it and
# prints, so a leaked name is a build failure here rather than a text scan.

set(FORT_SRCS p.f90 la_constants.f90 slassq.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/module_param_model_inquiry_inlined")

add_executable(f2c_module_param_model_inquiry_inlined_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_module_param_model_inquiry_inlined_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_module_param_model_inquiry_inlined_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/la_constants.cpp" "${GEN_DIR}/slassq.cpp"
            -o "${GEN_DIR}/f2c_module_param_model_inquiry_inlined_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/la_constants.cpp" "${GEN_DIR}/slassq.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] module_param_model_inquiry_inlined")
add_custom_target(f2c_module_param_model_inquiry_inlined_cpp
    DEPENDS "${GEN_DIR}/f2c_module_param_model_inquiry_inlined_cpp")

add_dependencies(all_fortran f2c_module_param_model_inquiry_inlined_${FC_COMPILER})
add_dependencies(all_cpp     f2c_module_param_model_inquiry_inlined_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(module_param_model_inquiry_inlined p.f90 la_constants.f90 slassq.f90)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "module_param_model_inquiry_inlined"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "module_param_model_inquiry_inlined" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("module_param_model_inquiry_inlined" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
