# gap_unf_write_tls_split — unformatted WRITE suppressed by f2c_write_depth TLS split
#
# main.f's unformatted WRITE(15) is lost because write_builder's ctor
# and dtor operate on different per-TU `static thread_local
# f2c_write_depth` copies.  prewrite.f is a separate TU that forces
# the linker to bind write_builder's inline ctor/dtor COMDAT to
# prewrite.o's copy; main.o's ctor then increments prewrite.o's depth
# while main.o's dtor decrements main.o's own → depth leaks → the 2nd
# WRITE(15) constructs with _suppressed=true and writes nothing.
#
# See main.f header comment for the full root-cause analysis.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS prewrite.f main.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_write_tls_split")
add_executable(f2c_gap_unf_write_tls_split_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_write_tls_split_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files, order from f2c_convert.txt) ─
alforce_add_convert(gap_unf_write_tls_split prewrite.f main.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable — ORDER MATTERS: prewrite.cpp MUST precede main.cpp ──
set(GENERATED_CPP
    "${GEN_DIR}/prewrite.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unf_write_tls_split_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_write_tls_split_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
target_include_directories(f2c_gap_unf_write_tls_split_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_write_tls_split_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unf_write_tls_split_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_write_tls_split_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_write_tls_split"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_write_tls_split" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_write_tls_split" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_unf_write_tls_split;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
