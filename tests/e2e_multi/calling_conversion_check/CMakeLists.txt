# Multi-file test: calling_conversion_check
# Tests Fortran calling conventions across separate compilation units.
#
# Targets:
#   f2c_calling_conversion_check_fortran  — compile all .f with gfortran
#   f2c_calling_conversion_check_cpp      — compile generated .cpp with g++
#
# Conversion (Fortran → C++) is done by the v2 pipeline.

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f func.f)

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/calling_conversion_check")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_calling_conversion_check_fortran ${FORT_SRCS})
set_target_properties(f2c_calling_conversion_check_fortran PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable ────────────────────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_calling_conversion_check_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/main.cpp" "${GEN_DIR}/func.cpp"
            -o "${GEN_DIR}/f2c_calling_conversion_check_cpp" -lm
    DEPENDS "${GEN_DIR}/main.cpp" "${GEN_DIR}/func.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] calling_conversion_check")
add_custom_target(f2c_calling_conversion_check_cpp DEPENDS "${GEN_DIR}/f2c_calling_conversion_check_cpp")

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_calling_conversion_check_fortran)
add_dependencies(all_cpp      f2c_calling_conversion_check_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(calling_conversion_check main.f func.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "calling_conversion_check"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "calling_conversion_check" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("calling_conversion_check" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
