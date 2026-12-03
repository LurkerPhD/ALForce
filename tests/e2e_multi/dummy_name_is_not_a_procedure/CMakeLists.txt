# Custom e2e_multi test: dummy_name_is_not_a_procedure
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/dummy_name_is_not_a_procedure")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_${FC_COMPILER}"
    COMMENT "dummy_name_is_not_a_procedure: Fortran placeholder")
add_custom_target(f2c_dummy_name_is_not_a_procedure_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_${FC_COMPILER}")
add_dependencies(all_fortran f2c_dummy_name_is_not_a_procedure_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_cpp"
    COMMENT "dummy_name_is_not_a_procedure: C++ placeholder")
add_custom_target(f2c_dummy_name_is_not_a_procedure_cpp
    DEPENDS "${GEN_DIR}/f2c_dummy_name_is_not_a_procedure_cpp")
add_dependencies(all_cpp f2c_dummy_name_is_not_a_procedure_cpp)

add_test(NAME "dummy_name_is_not_a_procedure"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_dummy_name_is_not_a_procedure.py")
set_tests_properties("dummy_name_is_not_a_procedure" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
