# gap_macro_block_comment_leaks_into_expansion — a preprocessed free-format
# unit includes a C header whose macro replacement list ends with a
# ``/* ... */`` block comment (PRIMA ppf.h: PRIMA_MAX_HIST_MEM_MB).  The
# Fortran reference (gfortran/ifort -cpp) removes the comment in translation
# phase 3, so the macro expands to the bare value.  alforce keeps the comment
# text in the replacement list and expands it into the Fortran source, where
# the prose re-lexes as operators, identifiers and numeric literals; the
# parameter initializer then fails to resolve ("unknown keyword" / "numeric
# lexer value has an ambiguous normalized source span") and the file produces
# no .cpp.
#
# Fortran: PASS (prints "MHM=300000000 N=300 SUM=45150")
# alforce: BUILD_FAIL (no .cpp produced for main.F90)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.F90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_macro_block_comment_leaks_into_expansion")

# ── 1) Fortran reference executable — .F90 is preprocessed by default, and
#         inc/ is on the include path, so the C comment is removed before
#         the Fortran tokenizer runs.
add_executable(f2c_gap_macro_block_comment_leaks_into_expansion_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_macro_block_comment_leaks_into_expansion_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_macro_block_comment_leaks_into_expansion_${FC_COMPILER} PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/inc")
add_dependencies(all_fortran f2c_gap_macro_block_comment_leaks_into_expansion_${FC_COMPILER})

# ── 2) Convert target (main.F90 only; inc/ppf_like.h is an include) ───────
alforce_add_convert(gap_macro_block_comment_leaks_into_expansion main.F90)

# ── 3) C++ executable ────────────────────────────────────────────────────
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_macro_block_comment_leaks_into_expansion_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_macro_block_comment_leaks_into_expansion_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_macro_block_comment_leaks_into_expansion_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_macro_block_comment_leaks_into_expansion_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_macro_block_comment_leaks_into_expansion_cpp
    f2c_gap_macro_block_comment_leaks_into_expansion_convert)
add_dependencies(all_cpp f2c_gap_macro_block_comment_leaks_into_expansion_cpp)

# ── 4) CTest — compare Fortran vs C++ output ────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_macro_block_comment_leaks_into_expansion"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_macro_block_comment_leaks_into_expansion" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_macro_block_comment_leaks_into_expansion" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
