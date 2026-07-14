# gap_wh_partn1_2 — cross-file contamination: ENTRY with different first arg
# Extracted from benchmarks/NASTRAN-95/source/mis/partn1.f + mpyl.f
#
# Gap: when a subroutine has A as a 2D dummy array (DIMENSION A(N,M))
# and an ENTRY point with a different first argument (X instead of A),
# the type resolver treats 'A' as an array globally.
# This causes a.data() to be emitted on scalar f2c_integer 'a'.

include(../cmake/deepf2c_test.cmake)

set(FORT_SRCS contam.f target.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_wh_partn1_2")
add_executable(f2c_gap_wh_partn1_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_wh_partn1_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (both files for cross-file context) ─
deepf2c_add_convert(gap_wh_partn1_2 contam.f target.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (both .cpp files) ──
set(GENERATED_CPP
    "${GEN_DIR}/contam.cpp"
    "${GEN_DIR}/target.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_wh_partn1_2_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_wh_partn1_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_wh_partn1_2_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_wh_partn1_2_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_wh_partn1_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_wh_partn1_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_wh_partn1_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_wh_partn1_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_wh_partn1_2" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_wh_partn1_2;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
