cmake_minimum_required(VERSION 3.16)
project(gap_empty_interface_module LANGUAGES NONE)

enable_testing()

add_test(
    NAME gap_empty_interface_module
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_empty_module.py"
        --fc "${FC_COMPILER}"
        --test-dir "${CMAKE_CURRENT_SOURCE_DIR}"
        --build-dir "${CMAKE_BINARY_DIR}")

set_tests_properties(gap_empty_interface_module PROPERTIES
    TIMEOUT 120
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
