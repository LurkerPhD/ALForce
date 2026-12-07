# gap_io_list_call_hidden_len — a call reachable only through an I/O
# statement's item list must be counted and ABI-classified like any other.
#
# Before the fix main.h declared IFUN with one void* (the fallback's default
# when the counter reports nothing for the name) while main.cpp passed three
# slots — the generated file does not compile against its own header.
#
# main.f is converted; driver.f and stubs.f stay Fortran (stubs.f provides
# IFUN for both executables and, being outside the conversion, keeps the
# callee undefined so the fallback declaration is what gets tested).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f main.f stubs.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_io_list_call_hidden_len")
add_executable(f2c_gap_io_list_call_hidden_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_io_list_call_hidden_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only files listed in f2c_convert.txt) ─
alforce_add_convert(gap_io_list_call_hidden_len driver.f main.f stubs.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f + stubs.f are Fortran, main.cpp is C++) ──
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_io_list_call_hidden_len_cpp
    driver.f ${GENERATED_CPP} stubs.f)
set_target_properties(f2c_gap_io_list_call_hidden_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_io_list_call_hidden_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_io_list_call_hidden_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_io_list_call_hidden_len_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_io_list_call_hidden_len_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_io_list_call_hidden_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_io_list_call_hidden_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_io_list_call_hidden_len" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_io_list_call_hidden_len;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
