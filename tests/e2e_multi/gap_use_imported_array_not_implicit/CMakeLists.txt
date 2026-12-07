include(../../cmake/alforce_test.cmake)
set(FORT_SRCS main.f90 sub.f90 mod.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_imported_array_not_implicit")
add_executable(f2c_gap_use_imported_array_not_implicit_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_imported_array_not_implicit_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
alforce_add_convert(gap_use_imported_array_not_implicit mod.f90 sub.f90)
set(GENERATED_CPP "${GEN_DIR}/mod.cpp" "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_use_imported_array_not_implicit_cpp main.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_use_imported_array_not_implicit_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}" LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_imported_array_not_implicit_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_imported_array_not_implicit_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(all_fortran f2c_gap_use_imported_array_not_implicit_${FC_COMPILER})
add_dependencies(all_cpp f2c_gap_use_imported_array_not_implicit_cpp)
add_test(NAME "gap_use_imported_array_not_implicit"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_imported_array_not_implicit" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}" ${_int8_flag})
set_tests_properties("gap_use_imported_array_not_implicit" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_use_imported_array_not_implicit;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}")
