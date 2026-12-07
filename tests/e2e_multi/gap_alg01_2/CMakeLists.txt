# gap_alg01_2 — COMMON-free unit must not emit project-wide COMMON decls
# Source: benchmarks/NASTRAN-95/source/mis/alg01.f (stem alg01)
# Prod cycle: mis/alg01  Failure: DIFF D10-01-1A (4 diffs, retried 3x)
#
# Root cause: LowerToCppIRPass (src/passes/lower_to_cppir.py, since
# d0574362 "fix: common_5") adds #include "common_blocks.h" whenever the
# GLOBAL ctx.common_blocks_ir is non-empty.  alg01.f declares NO COMMON,
# yet in a multi-file conversion (NASTRAN: any file with COMMON exists)
# its .cpp declares all 387 project COMMON symbols.  Since d841abb4
# "fix: gap_alg29" those declarations are __attribute__((common)) ELF
# common symbols that participate in linker merging and shift .bss
# layout; the mixed NASTRAN binary's CEAD complex eigensolver reads
# uninitialized memory, so D10-01-1A (EPOINT 1020 at 1e-18 level) flips
# DIFF non-deterministically with layout (measured 0/7..4/5 FAIL across
# 30+ full-suite runs depending on binary layout; the alg01 cycle hit
# 3/3).  The ALG01 arithmetic itself is bit-identical to gfortran.
#
# This test pins the deterministic translation defect: a COMMON-free
# unit converted alongside COMMON-bearing units must not include
# common_blocks.h.  Current alforce FAILs the structural assertion
# (CTest "gap_alg01_2_check"); a per-file COMMON include (the file's own
# COMMON blocks, not the global ctx.common_blocks_ir) fixes it.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f alg01_nocm.f common_src.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_alg01_2")
add_executable(f2c_gap_alg01_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_alg01_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — alg01_nocm.f + common_src.f) ──
alforce_add_convert(gap_alg01_2 alg01_nocm.f common_src.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f is Fortran, converted units are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/alg01_nocm.cpp"
    "${GEN_DIR}/common_src.cpp"
    "${GEN_DIR}/common_blocks.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_alg01_2_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_alg01_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_alg01_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_alg01_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_alg01_2_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_alg01_2_cpp)

# ── 4) CTest — (a) structural assertion (main test: FAILs now),
#            (b) run comparison (auxiliary) ──
# Structural assertion: alg01_nocm.f has no COMMON, so its generated
# .cpp must not include common_blocks.h (project-wide COMMON storage).
# Current alforce emits the include (LowerToCppIRPass uses the GLOBAL
# ctx.common_blocks_ir instead of this file's COMMON blocks) → FAILs.
add_test(NAME "gap_alg01_2"
    COMMAND ${Python3_EXECUTABLE} -c
        "import pathlib,sys; p=pathlib.Path(r'${GEN_DIR}/alg01_nocm.cpp'); t=p.read_text(); \
sys.exit(0 if '#include \"common_blocks.h\"' not in t else 1)")
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_alg01_2_run"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_alg01_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_alg01_2_run" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_alg01_2;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}")
