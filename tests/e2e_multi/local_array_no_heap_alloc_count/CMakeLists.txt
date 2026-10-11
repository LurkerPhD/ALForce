cmake_minimum_required(VERSION 3.16)
project(local_array_no_heap_alloc_count LANGUAGES NONE)

enable_testing()

# Custom scenario test: the verdict is an allocation COUNT taken with the
# allocator's own hooks (--wrap=malloc/--wrap=calloc), which the standard e2e
# classes cannot express (no per-test link flags, and the run-and-diff harness
# feeds stdin=DEVNULL and compares only stdout).  The test transpiles the
# fixture, builds the generated C++ twice -- plain (for the stdout comparison)
# and with the interposition probe -- and asserts both that the output matches
# gfortran and that a 200000-call loop does not allocate once per call.
add_test(
    NAME local_array_no_heap_alloc_count
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_alloc_count.py"
        --fc "${FC_COMPILER}"
        --test-dir "${CMAKE_CURRENT_SOURCE_DIR}"
        --build-dir "${CMAKE_BINARY_DIR}")

set_tests_properties(local_array_no_heap_alloc_count PROPERTIES
    TIMEOUT 300
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
