# Multi-file survey test: validates survey.json structural metadata
# Also builds Fortran and C++ executables for compatibility with run.py

set(FORT_SRCS main.f calc_mod.f90 shared.f)

# Project root
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${PROJ_ROOT}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_multi_survey_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_survey_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${CMAKE_BINARY_DIR}/gen/multi_survey"
)
add_dependencies(all_fortran f2c_multi_survey_${FC_COMPILER})

# ── 2) C++ executable (all 3 files converted) ────────────────
include(../cmake/deepf2c_test.cmake)
deepf2c_add_convert(multi_survey main.f calc_mod.f90 shared.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_survey")
set(CPP_SOURCES
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/calc_mod.cpp"
    "${GEN_DIR}/shared.cpp"
    "${GEN_DIR}/common_blocks.cpp"
)
set_source_files_properties(${CPP_SOURCES} PROPERTIES GENERATED TRUE)
add_executable(f2c_multi_survey_cpp ${CPP_SOURCES})
set_target_properties(f2c_multi_survey_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_multi_survey_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src")
target_link_libraries(f2c_multi_survey_cpp PRIVATE m)
add_dependencies(f2c_multi_survey_cpp f2c_multi_survey_convert)
add_dependencies(all_cpp f2c_multi_survey_cpp)

# ── 3) CTest: survey validation (not diff) ──────────────────
add_test(NAME "multi_survey"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_survey.py")
set_tests_properties("multi_survey" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
