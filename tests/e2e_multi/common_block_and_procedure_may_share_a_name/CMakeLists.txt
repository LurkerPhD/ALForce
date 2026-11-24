# Custom e2e_multi test: common_block_and_procedure_may_share_a_name
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/common_block_and_procedure_may_share_a_name")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_${FC_COMPILER}"
    COMMENT "common_block_and_procedure_may_share_a_name: Fortran placeholder")
add_custom_target(f2c_common_block_and_procedure_may_share_a_name_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_${FC_COMPILER}")
add_dependencies(all_fortran f2c_common_block_and_procedure_may_share_a_name_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_cpp"
    COMMENT "common_block_and_procedure_may_share_a_name: C++ placeholder")
add_custom_target(f2c_common_block_and_procedure_may_share_a_name_cpp
    DEPENDS "${GEN_DIR}/f2c_common_block_and_procedure_may_share_a_name_cpp")
add_dependencies(all_cpp f2c_common_block_and_procedure_may_share_a_name_cpp)

add_test(NAME "common_block_and_procedure_may_share_a_name"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_common_block_and_procedure_may_share_a_name.py")
set_tests_properties("common_block_and_procedure_may_share_a_name" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
