# gap_ais — local variable name collides with project-wide function call target
# Source: benchmarks/NASTRAN-95/source/mis/ais.f (+ dkl.f, triaad.f)
#
# Gap: AIS declares DKL as a local DOUBLE PRECISION variable. In the full
# NASTRAN project, mis/triaad.f calls DKL(...) as a FUNCTION. alforce's
# _lower_hir_decl guard "if vname in ctx.all_call_targets: continue"
# (src/lowering/stmt_hir.py:1586) reads ctx.all_call_targets, which is
# accumulated across ALL units of the whole project, not just the current
# unit. So the local declaration of DKL in AIS is dropped and the generated
# C++ fails to compile with "'dkl' was not declared in this scope".
#
# Root cause: stmt_hir.py `_lower_hir_decl` — the all_call_targets guard is
# project-wide but the comment says "in this unit". The fix should scope the
# guard to the current unit's own call targets (per-unit call targets),
# so a genuine local variable that merely shares a name with a function
# called elsewhere keeps its declaration.
#
# gfortran: OK (driver.f + gap_ais.f + gap_dkl.f + gap_call.f)
# alforce:  FAIL (BUILD_FAIL — 'dkl' was not declared in this scope)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f gap_ais.f gap_dkl.f gap_call.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_ais")
add_executable(f2c_gap_ais_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_ais_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — all 3 files for cross-file context) ─
alforce_add_convert(gap_ais gap_ais.f gap_dkl.f gap_call.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, .cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_ais.cpp"
    "${GEN_DIR}/gap_dkl.cpp"
    "${GEN_DIR}/gap_call.cpp")
# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_ais.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_dkl.f" COMMON_LINES_SUBS REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_SUBS)
    set(HAS_COMMON TRUE)
endif()
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/gap_call.f" COMMON_LINES_CALL REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES_CALL)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_ais_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_ais_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_ais_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_ais_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_ais_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_ais_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_ais"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_ais" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_ais" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_ais;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
