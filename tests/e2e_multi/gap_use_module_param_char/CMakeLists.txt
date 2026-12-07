# gap_use_module_param_char — USE-imported module PARAMETER constant is not
# exported by the module header; the consumer emits a bare identifier.
# Extracted from benchmarks/MYSTRAN/Source/LK4/DSBAND_PREFAC.f
#
# Gap: DSBAND_PREFAC.f does
#     USE ARPACK_LANCZOS_EIG, ONLY : dsaupd, dseupd, cr13_a
# where cr13_a is a module PARAMETER (character(1*byte), parameter :: cr13_a
# = char(13)). alforce emits `cr13_a` as a bare identifier in the consumer
# (no F2C_ABI_MODULE prefix, no declaration), and the module header never
# exports PARAMETER constants (plain module variables like modnam1/logfil
# DO get extern declarations). g++ fails with:
#     'cr13_a' was not declared in this scope
#
# Minimal repro: mod.f defines CHARACTER(LEN=1), PARAMETER :: CR13 =
# CHAR(13); subs.f imports it via USE GAP_MOD, ONLY: CR13. Cross-file
# conversion makes subs.cpp reference bare `cr13` with no declaration.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f subs.f mod.f)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_module_param_char")
add_executable(f2c_gap_use_module_param_char_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_module_param_char_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (pipeline — both mod.f and subs.f so the
#       cross-file module PARAMETER reference reproduces) ──────
alforce_add_convert(gap_use_module_param_char mod.f subs.f)

# ── 3) C++ executable: Fortran driver + converted mod.cpp + subs.cpp.
#       subs.cpp references bare `cr13` (no declaration anywhere) →
#       compile error 'cr13' was not declared in this scope. ──
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/subs.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_use_module_param_char_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_use_module_param_char_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_use_module_param_char_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_use_module_param_char_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_use_module_param_char_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_use_module_param_char_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_module_param_char"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_module_param_char" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_module_param_char" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_use_module_param_char;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
