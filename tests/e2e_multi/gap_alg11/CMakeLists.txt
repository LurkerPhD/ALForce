# gap_alg11 — external function called inside an intrinsic gets no #include
# Extracted from benchmarks/NASTRAN-95/source/mis/alg11.f (stem alg11, BUILD_FAIL)
#
# Gap: CrossFileIncludePass._scan_expr_for_calls does not recurse into the
# arguments of an intrinsic HirFunctionCall.  SQRT(ALG9(HS,S,V2)) — ALG9 an
# external function defined in another file — is therefore never scanned,
# mis/alg9.h is not #included, and g++ fails with:
#   error: 'alg9_' was not declared in this scope
#
# caller.f has the SQRT(ALG9(...)) call, lib.f defines ALG9.  Both are
# converted to C++; keeping lib.f in the project makes func_def_file register
# alg9 (an implicit external call would instead get a forward declaration and
# compile fine).  Top-level external calls (ALG2/3/4/5/7 in alg11.f) DO get
# their headers included — only the call nested in an intrinsic is missed.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f caller.f lib.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_alg11")
add_executable(f2c_gap_alg11_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_alg11_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — caller.f + lib.f for cross-file context) ─
alforce_add_convert(gap_alg11 caller.f lib.f)

# ── 3) C++ executable (driver.f is Fortran entry, caller.cpp+lib.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/caller.cpp"
    "${GEN_DIR}/lib.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_alg11_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_alg11_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_alg11_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_alg11_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_alg11_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_alg11_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_alg11"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_alg11" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_alg11" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_alg11;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
