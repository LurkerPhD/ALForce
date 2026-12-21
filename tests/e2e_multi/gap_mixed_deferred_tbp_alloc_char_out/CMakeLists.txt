# gap_mixed_deferred_tbp_alloc_char_out — converted C++ caller vs
# native-Fortran concrete implementation of a deferred TBP with a
# `character(len=:), allocatable, intent(out)` dummy argument.
#
# Source: benchmark/028-tblite/tblite/build/_deps/toml-f-src/src/tomlf/de/parser.f90
#         (calls lexer%get_info("filename", filename) and lexer%extract_string(...))
# Prod cycle: build/_deps/toml-f-src/src/tomlf/de/parser.f90
#             CRASHED tftest and tblite suite (SIGSEGV, suite exited 8)
#
# Fortran:   PASS (all 4 configs; prints RESULT: 1 / PASS)
# alforce:   FAIL (native callee SIGSEGV: hidden length pointer passed as 0x0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 abc_mod.f90 lexer_mod.f90 consumer.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_deferred_tbp_alloc_char_out")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_deferred_tbp_alloc_char_out_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_deferred_tbp_alloc_char_out_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_deferred_tbp_alloc_char_out_${FC_COMPILER})

# ── 2) Convert target (pipeline) ───────────────────────────────
alforce_add_convert(gap_mixed_deferred_tbp_alloc_char_out ${FORT_SRCS})

# ── 3) C++ executable (Fortran driver + abc_mod + lexer_mod, C++ consumer) ──
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp
    driver.f90 abc_mod.f90 lexer_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp f2c_gap_mixed_deferred_tbp_alloc_char_out_convert)
add_dependencies(all_cpp f2c_gap_mixed_deferred_tbp_alloc_char_out_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_deferred_tbp_alloc_char_out"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_deferred_tbp_alloc_char_out" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_deferred_tbp_alloc_char_out" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
