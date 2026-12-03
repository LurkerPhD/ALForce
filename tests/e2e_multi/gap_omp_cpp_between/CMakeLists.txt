# Custom e2e_multi test: gap_omp_cpp_between
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_omp_cpp_between")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_omp_cpp_between_${FC_COMPILER}"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_omp_cpp_between_${FC_COMPILER}"
    COMMENT "gap_omp_cpp_between: Fortran placeholder")
add_custom_target(f2c_gap_omp_cpp_between_${FC_COMPILER}
    DEPENDS "${GEN_DIR}/f2c_gap_omp_cpp_between_${FC_COMPILER}")
add_dependencies(all_fortran f2c_gap_omp_cpp_between_${FC_COMPILER})

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_omp_cpp_between_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_gap_omp_cpp_between_cpp"
    COMMENT "gap_omp_cpp_between: C++ placeholder")
add_custom_target(f2c_gap_omp_cpp_between_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_omp_cpp_between_cpp")
add_dependencies(all_cpp f2c_gap_omp_cpp_between_cpp)

add_test(NAME "gap_omp_cpp_between"
    COMMAND pytest --no-cov -q
        "${CMAKE_CURRENT_SOURCE_DIR}/test_gap_omp_cpp_between.py")
set_tests_properties("gap_omp_cpp_between" PROPERTIES
    TIMEOUT 300 WORKING_DIRECTORY "${F2C_PROJ_ROOT}")
