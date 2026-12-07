# Multi-file test: logical_actual_widens_to_f2c_l4
# A LOGICAL dummy's actual must be widened to f2c_l4 at the ABI boundary.
#
# The three files are the point, not packaging: `p.f` calls into `tryit.f`,
# which calls into `probe.f`.  PROBE reads its dummy as a 4-byte f2c_l4, so a
# 1-byte C++ `bool` actual (which is what a relational expression becomes)
# leaves the high 3 bytes as stack garbage and .FALSE. reads as .TRUE.
# Putting the call in the same translation unit as the callee would let the
# compiler inline it and hide exactly that, so they stay apart.
#
# Source: TESTING/MATGEN/slatms.f:797 (and 11 more in MATGEN).

set(FORT_SRCS p.f tryit.f probe.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/logical_actual_widens_to_f2c_l4")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_logical_actual_widens_to_f2c_l4_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_logical_actual_widens_to_f2c_l4_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable ────────────────────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_logical_actual_widens_to_f2c_l4_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/probe.cpp"
            -o "${GEN_DIR}/f2c_logical_actual_widens_to_f2c_l4_cpp" -lm
    DEPENDS "${GEN_DIR}/p.cpp" "${GEN_DIR}/tryit.cpp" "${GEN_DIR}/probe.cpp"
            ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] logical_actual_widens_to_f2c_l4")
add_custom_target(f2c_logical_actual_widens_to_f2c_l4_cpp
    DEPENDS "${GEN_DIR}/f2c_logical_actual_widens_to_f2c_l4_cpp")

add_dependencies(all_fortran f2c_logical_actual_widens_to_f2c_l4_${FC_COMPILER})
add_dependencies(all_cpp     f2c_logical_actual_widens_to_f2c_l4_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(logical_actual_widens_to_f2c_l4 p.f tryit.f probe.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "logical_actual_widens_to_f2c_l4"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "logical_actual_widens_to_f2c_l4" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("logical_actual_widens_to_f2c_l4" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
