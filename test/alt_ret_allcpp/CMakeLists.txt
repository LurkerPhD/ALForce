# Test: alt_ret_allcpp — both files converted to C++, compare vs pure Fortran
# Tests ABI compatibility of alternate-return calls across separate files
# when both sides are converted to C++.

set(FORT_SRCS main.f sub.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/alt_ret_allcpp")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_alt_ret_allcpp_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_alt_ret_allcpp_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${FORT_EXE_DIR}"
)

# ── 2) C++ executable (all .cpp) ──────────────────────────────
add_custom_target(f2c_alt_ret_allcpp_cpp
    COMMAND ${CMAKE_COMMAND} -E make_directory "${CPP_EXE_DIR}"
    COMMAND bash -c "\"${CMAKE_CXX_COMPILER}\" -std=c++17 \
        -I\"${GEN_DIR}\" \
        -I\"${PROJECT_SOURCE_DIR}/..\" \
        \"${GEN_DIR}\"/*.cpp \
        -o \"${CPP_EXE_DIR}/f2c_alt_ret_allcpp_cpp\" -lm"
    COMMENT "[c++] alt_ret_allcpp"
)

add_dependencies(all_fortran  f2c_alt_ret_allcpp_${FC_COMPILER})
add_dependencies(all_cpp      f2c_alt_ret_allcpp_cpp)
