# Test: alt_ret_allcpp — both files converted to C++, compare vs pure Fortran
# Tests ABI compatibility of alternate-return calls across separate files
# when both sides are converted to C++.

set(FORT_SRCS main.f sub.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/alt_ret_allcpp")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_alt_ret_allcpp_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_alt_ret_allcpp_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (all .cpp) ──────────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_alt_ret_allcpp_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/main.cpp" "${GEN_DIR}/sub.cpp"
            -o "${GEN_DIR}/f2c_alt_ret_allcpp_cpp" -lm
    DEPENDS "${GEN_DIR}/main.cpp" "${GEN_DIR}/sub.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] alt_ret_allcpp")
add_custom_target(f2c_alt_ret_allcpp_cpp DEPENDS "${GEN_DIR}/f2c_alt_ret_allcpp_cpp")

add_dependencies(all_fortran  f2c_alt_ret_allcpp_${FC_COMPILER})
add_dependencies(all_cpp      f2c_alt_ret_allcpp_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(alt_ret_allcpp main.f sub.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "alt_ret_allcpp"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "alt_ret_allcpp" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("alt_ret_allcpp" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
