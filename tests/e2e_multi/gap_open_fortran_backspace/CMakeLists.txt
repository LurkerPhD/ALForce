# gap_open_fortran_backspace — mixed C++ OPEN/READ/BACKSPACE + Fortran READ
# Source: benchmarks/MYSTRAN/Source/UTIL/FILE_OPEN.f90 (FILE_OPEN) +
#         LK1/L1U/NEXTC.f90 (READ + BACKSPACE on the input unit)
# Prod cycle: UTIL/FILE_OPEN  Failure: DIFF (103_one_subcase.bdf, 21 diffs)
# Root cause: a unit opened by FILE_OPEN (C++) carries a C++ FILE* AND a
# second connection registered with libgfortran.  BACKSPACE executed from
# a converted routine computes the record target from the C++ FILE*
# position (not where the Fortran runtime is reading), then
# sync_position_to_fortran reopens the Fortran connection at the wrong
# offset, so the next native Fortran READ resumes mid-file and skips
# cards (MYSTRAN bulk-data scan drops lines, LMATL stays 0, BD_MAT1
# aborts with 'TOO MANY MAT1 ENTRIES; LIMIT = 0').
#
# io_cpp.f90 (converted to C++) holds OPEN_READ_FILE / READ_ONE_CPP /
# BACKSPACE_CPP; driver.f (native Fortran) interleaves its own READS.
# Pure-Fortran run prints LINE2/LINE3/LINE3 (READ_ONE consumes line 1,
# the two driver READS get lines 2/3, BACKSPACE re-reads line 3); the
# mixed build prints LINE1/LINE2/LINE1 — the C++ BACKSPACE resyncs the
# Fortran connection to the C++-side offset (after line 1) and the last
# READ gets line 1 again.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f io_cpp.f90)

# ── 1) Fortran executable (reference) ────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_open_fortran_backspace")
add_executable(f2c_gap_open_fortran_backspace_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_open_fortran_backspace_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — io_cpp.f90 to C++) ─────────
alforce_add_convert(gap_open_fortran_backspace io_cpp.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f Fortran, io_cpp.cpp C++) ─────
set(GENERATED_CPP
    "${GEN_DIR}/io_cpp.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_open_fortran_backspace_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_open_fortran_backspace_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_open_fortran_backspace_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_open_fortran_backspace_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_open_fortran_backspace_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_open_fortran_backspace_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_open_fortran_backspace"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_open_fortran_backspace" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_open_fortran_backspace" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_open_fortran_backspace;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
