# Custom e2e_multi test: gap_etime_function_form
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_etime_function_form")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_etime_function_form_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_etime_function_form_${FC_COMPILER}"
    COMMENT "gap_etime_function_form: Fortran placeholder")
add_custom_target(f2c_gap_etime_function_form_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_gap_etime_function_form_${FC_COMPILER}")
add_dependencies(all_fortran f2c_gap_etime_function_form_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_etime_function_form_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_etime_function_form_cpp"
    COMMENT "gap_etime_function_form: C++ placeholder")
add_custom_target(f2c_gap_etime_function_form_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_etime_function_form_cpp")
add_dependencies(all_cpp f2c_gap_etime_function_form_cpp)

add_test(NAME "gap_etime_function_form"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_gap_etime_function_form.py")
set_tests_properties("gap_etime_function_form" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
