include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f stubs.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_ai_func_type")
add_executable(f2c_gap_ai_func_type_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_ai_func_type_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

alforce_add_convert(gap_ai_func_type main.f stubs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set(HAS_COMMON FALSE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_ai_func_type_cpp driver.f stubs.f ${GENERATED_CPP})
set_target_properties(f2c_gap_ai_func_type_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_ai_func_type_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_ai_func_type_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_ai_func_type_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_ai_func_type_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_ai_func_type"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_ai_func_type" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_ai_func_type" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_ai_func_type;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
