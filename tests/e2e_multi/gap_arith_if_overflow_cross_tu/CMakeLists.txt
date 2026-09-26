# Multi-file test: gap_arith_if_overflow_cross_tu
# Arithmetic IF over an overflowing sort-key subtraction, ACROSS two
# translation units — the shape in which -fwrapv is load-bearing.
# Delete -fwrapv from tests/CMakeLists.txt and this case goes red.
#
# Targets:
#   f2c_gap_arith_if_overflow_cross_tu_fortran  — compile all .f with gfortran
#   f2c_gap_arith_if_overflow_cross_tu_cpp      — compile generated .cpp with g++
#
# Conversion (Fortran → C++) is done by the v2 pipeline.

# ── Source files ──────────────────────────────────────────────
set(FORT_SRCS main.f sorter.f)

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_arith_if_overflow_cross_tu")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_arith_if_overflow_cross_tu_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_arith_if_overflow_cross_tu_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable ────────────────────────────────────────
separate_arguments(_F2C_CXX_FLAGS_LIST UNIX_COMMAND "${CMAKE_CXX_FLAGS}")
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_arith_if_overflow_cross_tu_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    # ${CMAKE_CXX_FLAGS} carries the project's required build policy —
    # -fno-strict-aliasing, -fwrapv, -fno-tree-loop-distribute-patterns —
    # which the ordinary targets get automatically.  A hand-written compile
    # command bypasses that, and for THIS case the omission is the whole
    # point: without -fwrapv the subtraction below is optimized to
    # ``a < b`` and the answer flips (that is what the case exists to
    # catch).  Spelling the flags here again would be a second, drifting
    # copy of the policy.
    #
    # It must go through separate_arguments: passed directly, the flag
    # STRING reaches g++ as ONE argument with escaped spaces
    # ("-fno-strict-aliasing\ -fwrapv\ ..."), i.e. an unrecognized option —
    # the exact failure this case is supposed to detect, produced by the
    # harness instead of the compiler's optimizer.
    # -O2 is REQUIRED for this case to test anything.  gcc performs the
    # `a - b < 0` -> `a < b` rewrite only under optimization: at -O0 both
    # spellings agree, so a command without an -O level passes with or
    # without -fwrapv and the case cannot fail.  It was written that way
    # (plain `-g`, i.e. -O0) and was therefore vacuous — measured: with
    # -fwrapv deleted from the project flags the -O0 binary still printed
    # the correct RESULT=-1, while the -O2 one printed RESULT=1.  Do not
    # drop this flag; an optimization-level change here silently disarms
    # the guard.
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -O2 -g ${_F2C_CXX_FLAGS_LIST}
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src"
            "${GEN_DIR}/main.cpp" "${GEN_DIR}/sorter.cpp"
            -o "${GEN_DIR}/f2c_gap_arith_if_overflow_cross_tu_cpp" -lm
    DEPENDS "${GEN_DIR}/main.cpp" "${GEN_DIR}/sorter.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_arith_if_overflow_cross_tu")
add_custom_target(f2c_gap_arith_if_overflow_cross_tu_cpp DEPENDS "${GEN_DIR}/f2c_gap_arith_if_overflow_cross_tu_cpp")

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_gap_arith_if_overflow_cross_tu_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_arith_if_overflow_cross_tu_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/deepf2c_test.cmake)
deepf2c_add_convert(gap_arith_if_overflow_cross_tu main.f sorter.f)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_arith_if_overflow_cross_tu"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_arith_if_overflow_cross_tu" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_arith_if_overflow_cross_tu" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
