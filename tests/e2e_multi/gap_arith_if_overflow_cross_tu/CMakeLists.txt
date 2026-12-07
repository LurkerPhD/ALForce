# Multi-file test: gap_arith_if_overflow_cross_tu
# Arithmetic IF over an overflowing sort-key subtraction, ACROSS two
# translation units — the shape in which the sign of that difference is
# decided by the compiler rather than by the source.
#
# What it guards now: the arithmetic IF must lower to the WRAPPING test
# (f2c::arith_if_neg/arith_if_zero, which take the difference in the unsigned
# domain).  It used to guard `-fwrapv` instead — the flag made the plain
# `a - b < 0` mean what Fortran means, and this case went red without it.
# The flag is gone (it cost ~21% on a BLAS-heavy build by blocking the
# dot-product reduction's vectorization) and the meaning is now in the
# emitted code, so what goes red is a revert of that lowering.
#
# Two translation units are still essential: gcc only rewrites `a - b < 0`
# into `a < b` when the function is NOT inlined, and in a single file the
# comparison sits in the same TU as its caller and gets inlined.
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
    # -fno-strict-aliasing, -fno-tree-loop-distribute-patterns — which the
    # ordinary targets get automatically.  Spelling the flags here again would
    # be a second, drifting copy of the policy.  (This case used to be the
    # reason -fwrapv lived in that policy; the arithmetic IF now carries the
    # wrapping meaning itself, so the policy no longer contains it.)
    #
    # It must go through separate_arguments: passed directly, the flag
    # STRING reaches g++ as ONE argument with escaped spaces
    # ("-fno-strict-aliasing\ -fno-tree-loop-distribute-patterns"), i.e. an
    # unrecognized option — a harness-produced failure, not the one this case
    # exists to catch.
    # -O2 is REQUIRED for this case to test anything.  The `a - b < 0` ->
    # `a < b` rewrite happens only under optimization: at -O0 both spellings
    # agree, so a command without an -O level cannot fail no matter what the
    # lowering emits.  It was written that way (plain `-g`, i.e. -O0) and was
    # therefore vacuous — measured: with the old lowering and -fwrapv deleted,
    # the -O0 binary still printed the correct RESULT=-1 while the -O2 one
    # printed RESULT=1.  Do not drop this flag; an optimization-level change
    # here silently disarms the guard.
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -O2 -g ${_F2C_CXX_FLAGS_LIST}
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/main.cpp" "${GEN_DIR}/sorter.cpp"
            -o "${GEN_DIR}/f2c_gap_arith_if_overflow_cross_tu_cpp" -lm
    DEPENDS "${GEN_DIR}/main.cpp" "${GEN_DIR}/sorter.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_arith_if_overflow_cross_tu")
add_custom_target(f2c_gap_arith_if_overflow_cross_tu_cpp DEPENDS "${GEN_DIR}/f2c_gap_arith_if_overflow_cross_tu_cpp")

# Wire into parent aggregate targets
add_dependencies(all_fortran  f2c_gap_arith_if_overflow_cross_tu_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_arith_if_overflow_cross_tu_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_arith_if_overflow_cross_tu main.f sorter.f)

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
