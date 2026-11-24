# Custom e2e_multi test: list_directed_bad_token_advances
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/list_directed_bad_token_advances")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_list_directed_bad_token_advances_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_list_directed_bad_token_advances_${FC_COMPILER}"
    COMMENT "list_directed_bad_token_advances: Fortran placeholder")
add_custom_target(f2c_list_directed_bad_token_advances_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_list_directed_bad_token_advances_${FC_COMPILER}")
add_dependencies(all_fortran f2c_list_directed_bad_token_advances_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_list_directed_bad_token_advances_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_list_directed_bad_token_advances_cpp"
    COMMENT "list_directed_bad_token_advances: C++ placeholder")
add_custom_target(f2c_list_directed_bad_token_advances_cpp
    DEPENDS "${GEN_DIR}/f2c_list_directed_bad_token_advances_cpp")
add_dependencies(all_cpp f2c_list_directed_bad_token_advances_cpp)

add_test(NAME "list_directed_bad_token_advances"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_list_directed_d_exponent.py")
set_tests_properties("list_directed_bad_token_advances" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
