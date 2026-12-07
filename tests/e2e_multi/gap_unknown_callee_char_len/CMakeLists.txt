# gap_unknown_callee_char_len — fallback fwd-decl undercounts hidden CHARACTER
# length for an unknown callee (cross-file scope leak).
# Source: benchmarks/NASTRAN-95/source/mds/btstrp.f
# Prod cycle: mds/btstrp  Failure: BUILD_FAIL
#
# Root cause: ForwardDeclPass._count_call_args() resolves CHARACTER actual
# args via gs.get() without setting the current unit to the scanned unit.
# CallABIClassifierPass leaves gs._current_unit at the LAST unit of the
# conversion; when the call's unit (file A) is not last, the CHARACTER arg
# does not resolve to CppStringType, so the hidden CHARACTER length slot is
# missing from the fallback decl (3 void* params) while call_hir.py emits a
# 4-arg call site -> g++ "too many arguments" BUILD_FAIL.
#
# File B is an empty subroutine that sorts after file A so B's unit becomes
# the stale _current_unit.  Both files must be converted.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f gap_unknown_callee_char_len_a.f gap_unknown_callee_char_len_b.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unknown_callee_char_len")
add_executable(f2c_gap_unknown_callee_char_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unknown_callee_char_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files, A first, B last) ─
alforce_add_convert(gap_unknown_callee_char_len
    gap_unknown_callee_char_len_a.f gap_unknown_callee_char_len_b.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry; a.cpp+b.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_unknown_callee_char_len_a.cpp"
    "${GEN_DIR}/gap_unknown_callee_char_len_b.cpp")
set(HAS_COMMON FALSE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unknown_callee_char_len_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unknown_callee_char_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unknown_callee_char_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unknown_callee_char_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_unknown_callee_char_len_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unknown_callee_char_len_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unknown_callee_char_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unknown_callee_char_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unknown_callee_char_len" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_unknown_callee_char_len;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
