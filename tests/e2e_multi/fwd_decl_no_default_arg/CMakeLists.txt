# Custom e2e_multi test: fwd_decl_no_default_arg
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/fwd_decl_no_default_arg")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_fwd_decl_no_default_arg_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_fwd_decl_no_default_arg_${FC_COMPILER}"
    COMMENT "fwd_decl_no_default_arg: Fortran placeholder")
add_custom_target(f2c_fwd_decl_no_default_arg_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_fwd_decl_no_default_arg_${FC_COMPILER}")
add_dependencies(all_fortran f2c_fwd_decl_no_default_arg_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_fwd_decl_no_default_arg_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_fwd_decl_no_default_arg_cpp"
    COMMENT "fwd_decl_no_default_arg: C++ placeholder")
add_custom_target(f2c_fwd_decl_no_default_arg_cpp
    DEPENDS "${GEN_DIR}/f2c_fwd_decl_no_default_arg_cpp")
add_dependencies(all_cpp f2c_fwd_decl_no_default_arg_cpp)

add_test(NAME "fwd_decl_no_default_arg"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_fwd_decl_no_default_arg.py")
set_tests_properties("fwd_decl_no_default_arg" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
