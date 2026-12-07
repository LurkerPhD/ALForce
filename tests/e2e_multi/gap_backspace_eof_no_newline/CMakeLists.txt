# gap_backspace_eof_no_newline — BACKSPACE after reading the LAST record
# of a file whose final record has NO trailing newline (EOF right after
# the record text).
#
# The Fortran driver writes a 3-line FORMATTED file via STREAM I/O so the
# final line "ENDDATA" is NOT terminated by a newline, then opens it
# through the converted C++ OPENFILE and reads cards in a loop.  When a
# LOAD card is found it calls the converted C++ NEXTC0LIKE, which reads
# the next card and — since it is not a continuation — BACKSPACEs the
# unit (the MYSTRAN LOADB0/NEXTC0 pattern).
#
# Pure-Fortran run: gfortran BACKSPACE rewinds to the start of the
# final (newline-less) record, the loop re-reads ENDDATA and terminates
# normally (GAP PASS).
# Mixed run: the converted BACKSPACE (f2c::UnitManager::backspace_unit →
# rewind_target) scans backwards for newlines; with no trailing newline
# on the last record the scan treats the PRECEDING record (LOAD) as the
# current one and rewinds past two records, so the main loop re-reads
# LOAD forever — an infinite READ/BACKSPACE loop (GAP FAIL / TIMEOUT).
#
# Production: MYSTRAN benchmark rforce_acc_negative.bdf TIMEOUT — the
# deck's BDF ends with "ENDDATA " (no newline); LOADB0 → BD_LOAD0 →
# NEXTC0 (converted C++) BACKSPACE rewinds to the LOAD card and LINK0
# spins.
#
# Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 +
#         LK1/L1U/NEXTC0.f90 + LK1/L1A/LOADB.f90
# Prod cycle: FILE_OPEN  Failure: TIMEOUT (rforce_acc_negative.bdf)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f openfile.f nextc0like.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_backspace_eof_no_newline")
add_executable(f2c_gap_backspace_eof_no_newline_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_backspace_eof_no_newline_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (openfile.f, nextc0like.f) ──
alforce_add_convert(gap_backspace_eof_no_newline openfile.f nextc0like.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, openfile.cpp and
#       nextc0like.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/openfile.cpp"
    "${GEN_DIR}/nextc0like.cpp")
# No COMMON blocks in either converted file → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_backspace_eof_no_newline_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_backspace_eof_no_newline_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_backspace_eof_no_newline_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_backspace_eof_no_newline_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_backspace_eof_no_newline_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_backspace_eof_no_newline_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_backspace_eof_no_newline"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_backspace_eof_no_newline" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_backspace_eof_no_newline" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
