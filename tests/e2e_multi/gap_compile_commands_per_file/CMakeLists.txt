cmake_minimum_required(VERSION 3.16)
project(gap_compile_commands_per_file LANGUAGES NONE)

enable_testing()

# Custom scenario test: the test provides its own compile_commands.json and
# builds the Fortran reference itself with the per-file flags encoded there.
add_test(
    NAME gap_compile_commands_per_file
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_compile_commands.py"
        --fc "${FC_COMPILER}"
        --test-dir "${CMAKE_CURRENT_SOURCE_DIR}"
        --build-dir "${CMAKE_BINARY_DIR}")

set_tests_properties(gap_compile_commands_per_file PROPERTIES
    TIMEOUT 120
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
