# Custom e2e_multi test: codegen_determinism
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/codegen_determinism")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_codegen_determinism_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_codegen_determinism_${FC_COMPILER}"
    COMMENT "codegen_determinism: Fortran placeholder")
add_custom_target(f2c_codegen_determinism_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_codegen_determinism_${FC_COMPILER}")
add_dependencies(all_fortran f2c_codegen_determinism_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_codegen_determinism_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_codegen_determinism_cpp"
    COMMENT "codegen_determinism: C++ placeholder")
add_custom_target(f2c_codegen_determinism_cpp
    DEPENDS "${GEN_DIR}/f2c_codegen_determinism_cpp")
add_dependencies(all_cpp f2c_codegen_determinism_cpp)

add_test(NAME "codegen_determinism"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_codegen_determinism.py")
set_tests_properties("codegen_determinism" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
