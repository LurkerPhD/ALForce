# Test: gap_array_constructor_bracket_implied_do
# A `[...]` array constructor must accept an implied-DO ac-value exactly as
# the `(/ ... /)` spelling does (F2018 R769/R770/R771).  Both files convert
# to C++ and the C++ executable's output is compared against pure Fortran.

set(FORT_SRCS chars_mod.f90 main.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_array_constructor_bracket_implied_do")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_array_constructor_bracket_implied_do_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_array_constructor_bracket_implied_do_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (all .cpp) ──────────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_array_constructor_bracket_implied_do_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/chars_mod.cpp" "${GEN_DIR}/main.cpp"
            -o "${GEN_DIR}/f2c_gap_array_constructor_bracket_implied_do_cpp" -lm
    DEPENDS "${GEN_DIR}/chars_mod.cpp" "${GEN_DIR}/main.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_array_constructor_bracket_implied_do")
add_custom_target(f2c_gap_array_constructor_bracket_implied_do_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_array_constructor_bracket_implied_do_cpp")

add_dependencies(all_fortran f2c_gap_array_constructor_bracket_implied_do_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_array_constructor_bracket_implied_do_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_array_constructor_bracket_implied_do chars_mod.f90 main.f90)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_array_constructor_bracket_implied_do"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_array_constructor_bracket_implied_do" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_array_constructor_bracket_implied_do" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
