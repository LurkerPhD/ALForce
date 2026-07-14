# gap_wh_pexit — cross-file EXTERNAL LINK type conflict (ENTRY pattern)
# Source: benchmarks/NASTRAN-95/source/mis/pexit.f, benchmarks/NASTRAN-95/source/mds/dummy.f
#
# Gap: deepf2c emits "extern void link_(...)" at file scope for EXTERNAL LINK
# called as CALL LINK(-1, NOSBE, 1) inside an IF block. But LINK is an ENTRY
# point in subroutine DUMMY, and gap_func.h declares "f2c_integer link_(...)".
# The result is a conflicting declaration compile error.
#
# Root cause 1: _count_call_args doesn't recurse into IF body lists, so "link"
#   is missing from call_arg_counts, bypassing the guard in Phase 1 EXTERNAL code.
# Root cause 2: _func_ret_types doesn't contain ENTRY point return types, so
#   the Phase 1 EXTERNAL code defaults to "void" instead of "f2c_integer".

include(../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f gap_call.f gap_func.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_wh_pexit")
add_executable(f2c_gap_wh_pexit_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_wh_pexit_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files for cross-file context) ─
deepf2c_add_convert(gap_wh_pexit gap_func.f gap_call.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, gap_call.cpp+gap_func.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_call.cpp"
    "${GEN_DIR}/gap_func.cpp")
# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_call.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_func.f" COMMON_LINES_SUBS REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_SUBS)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_wh_pexit_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_wh_pexit_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_wh_pexit_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_wh_pexit_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_wh_pexit_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_wh_pexit_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_wh_pexit"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_wh_pexit" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_wh_pexit" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_wh_pexit;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
