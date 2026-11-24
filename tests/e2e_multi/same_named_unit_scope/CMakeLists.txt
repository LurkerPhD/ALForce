# Custom e2e_multi test: same_named_unit_scope
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/same_named_unit_scope")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_same_named_unit_scope_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_same_named_unit_scope_${FC_COMPILER}"
    COMMENT "same_named_unit_scope: Fortran placeholder")
add_custom_target(f2c_same_named_unit_scope_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_same_named_unit_scope_${FC_COMPILER}")
add_dependencies(all_fortran f2c_same_named_unit_scope_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_same_named_unit_scope_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_same_named_unit_scope_cpp"
    COMMENT "same_named_unit_scope: C++ placeholder")
add_custom_target(f2c_same_named_unit_scope_cpp
    DEPENDS "${GEN_DIR}/f2c_same_named_unit_scope_cpp")
add_dependencies(all_cpp f2c_same_named_unit_scope_cpp)

add_test(NAME "same_named_unit_scope"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_same_named_unit_scope.py")
set_tests_properties("same_named_unit_scope" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
