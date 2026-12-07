# gap_open_fortran_read — mixed C++ OPEN + Fortran READ on same unit
# Source: benchmarks/NASTRAN-95/source/mds/nasopn.f
# Prod cycle: mds/nasopn  Failure: DIFF
# Root cause: unit_manager.h register_with_fortran_runtime passes
# _gfortran_st_open an IOPARM flags bitfield that does not match the
# gfortran 13 ABI (C++ uses 1<<7..1<<11; gfortran uses 1<<8..1<<12).
# The Fortran runtime therefore ignores FILE=, the unit stays
# unconnected, and a later Fortran READ falls back to fort.<unit>
# (empty file) → EOF → ERR/END branch → different output.
#
# main.f (Fortran) drives: OPENER (converted to C++) writes 'HELLO
# WORLD' to unit 11 then REWINDs; READER (native Fortran) reads unit
# 11.  Pure-Fortran build prints READ-OK; the mixed build's Fortran
# READ hits EOF on the fallback fort.11 and prints READ-FAIL.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f opener.f reader.f)

# ── 1) Fortran executable (reference) ────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_open_fortran_read")
add_executable(f2c_gap_open_fortran_read_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_open_fortran_read_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — only opener.f to C++) ────
alforce_add_convert(gap_open_fortran_read opener.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f + reader.f Fortran, opener.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/opener.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_open_fortran_read_cpp main.f reader.f ${GENERATED_CPP})
set_target_properties(f2c_gap_open_fortran_read_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_open_fortran_read_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_open_fortran_read_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_open_fortran_read_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_open_fortran_read_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_open_fortran_read"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_open_fortran_read" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_open_fortran_read" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_open_fortran_read;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
