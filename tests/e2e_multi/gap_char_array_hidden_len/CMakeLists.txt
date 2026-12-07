#include(../../cmake/alforce_test.cmake)

set(FORT_SRCS callee.f90 caller.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_array_hidden_len")
add_executable(f2c_gap_char_array_hidden_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_array_hidden_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target — only caller.f90 goes through alforce ──
alforce_add_convert(gap_char_array_hidden_len callee.f90 caller.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: converted caller.cpp + Fortran callee.f90 ──
set(GENERATED_CPP "${GEN_DIR}/caller.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_array_hidden_len_cpp callee.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_char_array_hidden_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_char_array_hidden_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_char_array_hidden_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_char_array_hidden_len_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_char_array_hidden_len_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_array_hidden_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_array_hidden_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_array_hidden_len" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_char_array_hidden_len;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
