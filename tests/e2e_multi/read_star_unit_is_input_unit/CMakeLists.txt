# Custom e2e_multi test: read_star_unit_is_input_unit
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/read_star_unit_is_input_unit")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_read_star_unit_is_input_unit_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_read_star_unit_is_input_unit_${FC_COMPILER}"
    COMMENT "read_star_unit_is_input_unit: Fortran placeholder")
add_custom_target(f2c_read_star_unit_is_input_unit_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_read_star_unit_is_input_unit_${FC_COMPILER}")
add_dependencies(all_fortran f2c_read_star_unit_is_input_unit_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_read_star_unit_is_input_unit_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_read_star_unit_is_input_unit_cpp"
    COMMENT "read_star_unit_is_input_unit: C++ placeholder")
add_custom_target(f2c_read_star_unit_is_input_unit_cpp
    DEPENDS "${GEN_DIR}/f2c_read_star_unit_is_input_unit_cpp")
add_dependencies(all_cpp f2c_read_star_unit_is_input_unit_cpp)

add_test(NAME "read_star_unit_is_input_unit"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_read_star_unit_stdin.py")
set_tests_properties("read_star_unit_is_input_unit" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
