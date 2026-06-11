# Multi-file test: calling_conversion_check
# Tests Fortran calling conventions across separate compilation units.
#
# Targets:
#   f2c_calling_conversion_check_fortran  — compile all .f with gfortran
#   f2c_calling_conversion_check_cpp      — compile generated .cpp with g++
#
# Conversion (Fortran → C++) is done by run.py directly.

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f func.f)

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/calling_conversion_check")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_calling_conversion_check_fortran ${FORT_SRCS})
set_target_properties(f2c_calling_conversion_check_fortran PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${FORT_EXE_DIR}"
)

# ── 2) C++ executable ────────────────────────────────────────
add_custom_target(f2c_calling_conversion_check_cpp
    COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
    COMMAND bash -c "\"${CMAKE_CXX_COMPILER}\" -std=c++17 \
        -I\"${GEN_DIR}\" \"${GEN_DIR}\"/*.cpp \
        -o \"${CPP_EXE_DIR}/f2c_calling_conversion_check_cpp\" -lm"
    COMMENT "[c++] calling_conversion_check"
)

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_calling_conversion_check_fortran)
add_dependencies(all_cpp      f2c_calling_conversion_check_cpp)
