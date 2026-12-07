# gap_alg29 — COMMON weak storage accumulates per converted C++ unit
# Source: benchmarks/NASTRAN-95/source/mis/alg29.f (stem alg29, BUILD_FAIL)
# Prod cycle: mis/alg29  Failure: BUILD_FAIL
# Root cause: common_blocks.h declares every COMMON block as
# __attribute__((weak)) char xxx_[N]; GNU ld keeps one .bss copy per
# translation unit that includes the header instead of merging them.
# .bss therefore grows by ~COMMON-total per converted stem; the 36th
# stem (alg29) pushed NASTRAN's .bss past 2^31 → R_X86_64_PC32
# relocation truncated to fit at link time.
#
# Minimal repro: fill1.f + fill2.f each declare COMMON /ZZZZZZ/ as a
# 1.2 GB DOUBLE PRECISION array.  Fortran link merges the .comm symbols
# into one 1.2 GB .bss (OK).  The C++ link keeps one weak copy per
# converted unit → 2.4 GB .bss → link fails with "relocation truncated
# to fit: R_X86_64_PC32".
#
# NOTE: common_blocks.cpp (strong definitions) is deliberately NOT added
# to the C++ executable — matching the NASTRAN build, where it is
# generated but never linked; a strong definition would override the
# weak copies and mask the accumulation.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f fill1.f fill2.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_alg29")
add_executable(f2c_gap_alg29_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_alg29_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — fill1.f + fill2.f) ─────────
alforce_add_convert(gap_alg29 fill1.f fill2.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f is Fortran, fill1.cpp+fill2.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fill1.cpp"
    "${GEN_DIR}/fill2.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_alg29_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_alg29_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_alg29_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_alg29_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_alg29_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_alg29_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_alg29"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_alg29" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_alg29" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_alg29;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
