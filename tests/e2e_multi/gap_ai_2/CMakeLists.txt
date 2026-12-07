include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f ai.f optpr2.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_ai_2")
add_executable(f2c_gap_ai_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_ai_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

alforce_add_convert(gap_ai_2 ai.f optpr2.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

set(GENERATED_CPP
    "${GEN_DIR}/ai.cpp"
    "${GEN_DIR}/optpr2.cpp")
set(HAS_COMMON TRUE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_ai_2_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_ai_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_ai_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_ai_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_ai_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_ai_2_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_ai_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_ai_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_ai_2" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_ai_2;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
