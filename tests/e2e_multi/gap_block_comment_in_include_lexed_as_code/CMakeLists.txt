# gap_block_comment_in_include_lexed_as_code — a preprocessed free-format
# unit includes a C header whose body is a ``/* ... */`` block comment.  The
# Fortran reference (gfortran/ifort -cpp) removes the comment in translation
# phase 3, so only the declarations after it survive.  alforce's include
# expansion keeps the comment text and re-lexes it in free form; the scanner
# merges a name followed by digits (``July 2020`` -> ``July2020``), so the
# merged token has no exact contiguous span and the source-cursor adapter
# raises "lexer token value cannot be mapped to one exact source interval".
# No SourceProgram is produced, and the .cpp is only a fallback stub.
#
# PRIMA shape: ``fortran/common/{consts,debug,huge,inf,infnan,memory}.F90``
# all open with ``#include "ppf.h"``, and ppf.h starts with the block comment
# "Coded by Zaikun ZHANG ... in July 2020."
#
# Fortran: PASS (prints PASS)
# alforce: BUILD_FAIL (no .cpp produced for main.F90)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.F90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_block_comment_in_include_lexed_as_code")

# ── 1) Fortran reference executable — .F90 is preprocessed by default, and
#         inc/ is on the include path, so the C comment is removed before
#         the Fortran tokenizer runs.
add_executable(f2c_gap_block_comment_in_include_lexed_as_code_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_block_comment_in_include_lexed_as_code_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_block_comment_in_include_lexed_as_code_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/inc")
add_dependencies(all_fortran f2c_gap_block_comment_in_include_lexed_as_code_${FC_COMPILER})

# ── 2) Convert target (main.F90 only; inc/prose.inc is an include) ────────
alforce_add_convert(gap_block_comment_in_include_lexed_as_code main.F90)

# ── 3) C++ executable ────────────────────────────────────────────────────
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_block_comment_in_include_lexed_as_code_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_block_comment_in_include_lexed_as_code_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_block_comment_in_include_lexed_as_code_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_block_comment_in_include_lexed_as_code_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_block_comment_in_include_lexed_as_code_cpp
    f2c_gap_block_comment_in_include_lexed_as_code_convert)
add_dependencies(all_cpp f2c_gap_block_comment_in_include_lexed_as_code_cpp)

# ── 4) CTest — compare Fortran vs C++ output ────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_block_comment_in_include_lexed_as_code"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_block_comment_in_include_lexed_as_code" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_block_comment_in_include_lexed_as_code" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
