# gap_xgpibs_2 — cross-stem interaction: xgpibs.f + optpr2.f both converted
# Source: benchmarks/NASTRAN-95/source/mis/xgpibs.f + optpr2.f
# Prod cycle: mis/xgpibs.f  Failure: BUILD_FAIL
# Root cause: edd-loop Makefile retains refs to reverted .cpp files
#             (optpr2.cpp deleted after CRASHED, but Makefile not regenerated)
#
# Both C++ translations compile correctly individually.
# This test verifies that when both are converted together,
# the build doesn't fail with missing-object errors.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f xgpibs.f optpr2.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_xgpibs_2")
add_executable(f2c_gap_xgpibs_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_xgpibs_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files) ─
alforce_add_convert(gap_xgpibs_2 xgpibs.f optpr2.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f is Fortran, xgpibs.cpp+optpr2.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/xgpibs.cpp"
    "${GEN_DIR}/optpr2.cpp")
# Check for COMMON blocks
set(HAS_COMMON TRUE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_xgpibs_2_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_xgpibs_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_xgpibs_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_xgpibs_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_xgpibs_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_xgpibs_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_xgpibs_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_xgpibs_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_xgpibs_2" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_xgpibs_2;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
