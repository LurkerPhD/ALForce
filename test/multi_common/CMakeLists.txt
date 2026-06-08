# Multi-file test: multi_common
# Tests COMMON block sharing across multiple .f files.
#
# Targets:
#   f2c_multi_common_convert   — run pipeline on all .f files together
#   f2c_multi_common_fortran   — compile all .f with gfortran
#   f2c_multi_common_cpp       — compile generated .cpp with g++

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f set.f show.f)

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_common")

# Project root
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY DIRECTORY)

# ── 1) Convert target ────────────────────────────────────────
add_custom_target(f2c_multi_common_convert
    COMMAND ${Python3_EXECUTABLE}
        "${PROJ_ROOT}/run_pipeline.py"
        "${CMAKE_CURRENT_SOURCE_DIR}/main.f"
        "${CMAKE_CURRENT_SOURCE_DIR}/set.f"
        "${CMAKE_CURRENT_SOURCE_DIR}/show.f"
        --work-dir   "${CMAKE_BINARY_DIR}/work/multi_common"
        --output-dir "${GEN_DIR}"
        --force
        ${PIPE_EXTRA}
    WORKING_DIRECTORY "${PROJ_ROOT}"
    COMMENT "[f2c] multi_common"
)

# ── 2) Fortran executable ────────────────────────────────────
add_executable(f2c_multi_common_fortran ${FORT_SRCS})
set_target_properties(f2c_multi_common_fortran PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${FORT_EXE_DIR}"
)

# ── 3) C++ executable ────────────────────────────────────────
add_custom_target(f2c_multi_common_cpp
    COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
    COMMAND bash -c "\"${CMAKE_CXX_COMPILER}\" -std=c++17 \
        -I\"${GEN_DIR}\" \"${GEN_DIR}\"/*.cpp \
        -o \"${CPP_EXE_DIR}/f2c_multi_common_cpp\" -lm"
    DEPENDS f2c_multi_common_convert
    COMMENT "[c++] multi_common"
)

# Wire into parent aggregate targets
add_dependencies(all_convert  f2c_multi_common_convert)
add_dependencies(all_fortran  f2c_multi_common_fortran)
add_dependencies(all_cpp      f2c_multi_common_cpp)
