# Multi-file survey test: validates survey.json structural metadata
# Fortran executable only — survey validation is the primary test.

set(FORT_SRCS main.f calc_mod.f90 shared.f)

# Project root
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${PROJ_ROOT}" DIRECTORY)

# ── 1) Fortran executable (reference) ────────────────────────
add_executable(f2c_multi_survey_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_survey_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/gen/multi_survey"
)
add_dependencies(all_fortran f2c_multi_survey_${FC_COMPILER})

# ── 2) C++ executable (dummy — C++ conversion skipped for survey-only test) ──
# Creates an empty marker so the v2 runner can track that this target was built.
# The real test is the survey validation, not C++ output diff.
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_survey")
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_multi_survey_cpp"
    COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/f2c_multi_survey_cpp"
    COMMENT "multi_survey: C++ conversion skipped (survey-only test)")
add_custom_target(f2c_multi_survey_cpp
    DEPENDS "${GEN_DIR}/f2c_multi_survey_cpp")
add_dependencies(all_cpp f2c_multi_survey_cpp)

# ── 3) CTest: survey validation (standalone test) ────────────
add_test(NAME "multi_survey"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_survey.py")
set_tests_properties("multi_survey" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
