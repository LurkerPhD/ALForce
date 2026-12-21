# gap_mixed_char_star_seq_assoc_substr — native-Fortran caller passing a
# CHARACTER*1 array (hidden length 1) to a converted C++ callee whose dummy
# argument is CHARACTER*(*).
#
# Source: benchmark/024-nceplibs-w3emc/nceplibs-w3emc/src/mkfldsep.f
#         called from tests/test_mkfldsep.F90 (character * 1 csep(80))
# Prod cycle: src/mkfldsep.f
#             test_mkfldsep_4 and test_mkfldsep_d exited with STOP 10
#             (build_nceplibs_w3emc/bisect_logs/030.log)
#
# Root cause: Native Fortran (gfortran -fallow-argument-mismatch and ifort)
# passes hidden element length _f2c_len_csep = 1 for CHARACTER*1 buf(80),
# while writing s(1:lenin) = ' ', s(1:4) = '####', and write(s(8:13),'(I6.6)')
# directly into the contiguous buffer without clamping to len=1.
# In the converted C++ callee, f2c::fstring_view wraps (_p_s, _f2c_len_s=1):
#   - substr_bounds() in fortran_string.h clamps hi to len_=1, so
#     s({1, n}) = " " only blanks byte 1 and s({5, 7}) = "018" is dropped;
#   - fstring_view::write_substr() clamps hi to len_=1, so
#     f2c::sprintf(s, 8, 13, "(I6.6)"), val is dropped completely.
#
# Fortran:   PASS (all 4 configs; prints PASS)
# alforce:   FAIL (STOP 10 on byte 2 of s(1:19) = ' ')

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_char_star_seq_assoc_substr")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_char_star_seq_assoc_substr_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_char_star_seq_assoc_substr_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_char_star_seq_assoc_substr_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f, matching w3emc mixed build) ──
alforce_add_convert(gap_mixed_char_star_seq_assoc_substr sub.f)

# ── 3) C++ executable (driver.f90 native Fortran, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_char_star_seq_assoc_substr_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_char_star_seq_assoc_substr_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_char_star_seq_assoc_substr_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_char_star_seq_assoc_substr_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_char_star_seq_assoc_substr_cpp f2c_gap_mixed_char_star_seq_assoc_substr_convert)
add_dependencies(all_cpp f2c_gap_mixed_char_star_seq_assoc_substr_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_char_star_seq_assoc_substr"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_char_star_seq_assoc_substr" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_char_star_seq_assoc_substr" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
