include(../../cmake/alforce_test.cmake)
set(FORT_SRCS main.f host1.f host2.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_same_name_contains")
add_executable(f2c_gap_same_name_contains_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_same_name_contains_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
alforce_add_convert(gap_same_name_contains host1.f host2.f)
set(GENERATED_CPP "${GEN_DIR}/host1.cpp" "${GEN_DIR}/host2.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_same_name_contains_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_same_name_contains_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}" LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_same_name_contains_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_same_name_contains_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(all_fortran f2c_gap_same_name_contains_${FC_COMPILER})
add_dependencies(all_cpp f2c_gap_same_name_contains_cpp)
add_test(NAME "gap_same_name_contains"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_same_name_contains" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}" ${_int8_flag})
set_tests_properties("gap_same_name_contains" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_same_name_contains;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}")
