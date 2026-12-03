# Custom e2e_multi test: bound_pipeline_runtime
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/bound_pipeline_runtime")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_bound_pipeline_runtime_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_bound_pipeline_runtime_${FC_COMPILER}"
    COMMENT "bound_pipeline_runtime: Fortran placeholder")
add_custom_target(f2c_bound_pipeline_runtime_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_bound_pipeline_runtime_${FC_COMPILER}")
add_dependencies(all_fortran f2c_bound_pipeline_runtime_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_bound_pipeline_runtime_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_bound_pipeline_runtime_cpp"
    COMMENT "bound_pipeline_runtime: C++ placeholder")
add_custom_target(f2c_bound_pipeline_runtime_cpp
    DEPENDS "${GEN_DIR}/f2c_bound_pipeline_runtime_cpp")
add_dependencies(all_cpp f2c_bound_pipeline_runtime_cpp)

add_test(NAME "bound_pipeline_runtime"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_bound_pipeline_runtime.py")
set_tests_properties("bound_pipeline_runtime" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
