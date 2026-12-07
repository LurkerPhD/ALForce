# gap_unit5_fortran_cpp_stream — Fortran main opens unit 5, converted C++
# subroutine reads it, Fortran main reads it again.  Cross-language unit-5
# stream offset mismatch.
#
# Layout mirrors NASTRAN's mixed build:
#   main.f     — Fortran PROGRAM, NOT converted (like nastran.f90)
#   reader.f   — converted to C++ (like ffread: C++ READ(5) via f2c UnitManager)
#
# Root cause (verified):
#   unit_manager.h _sync_fortran_stdin() adopts a gfortran-opened unit 5
#   file via open_unit(5,...) → independent FILE* (offset starts at 0).
#   The gfortran runtime's own unit-5 stream is never advanced once the
#   reader is C++, so a later Fortran READ(5) reads from the file start.
#   All-Fortran build shares one gfortran stream → sequential offsets.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f reader.f)

# ── 1) Fortran executable (all-Fortran reference) ────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unit5_fortran_cpp_stream")
add_executable(f2c_gap_unit5_fortran_cpp_stream_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unit5_fortran_cpp_stream_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (f2c_convert.txt selects reader.f only) ──
alforce_add_convert(gap_unit5_fortran_cpp_stream main.f reader.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (Fortran main + converted subroutine) ──────
set(GENERATED_CPP
    "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unit5_fortran_cpp_stream_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unit5_fortran_cpp_stream_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unit5_fortran_cpp_stream_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unit5_fortran_cpp_stream_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Input file for unit 5 — lives under build/<test>/data/ (NOT gen/) so that
# _prune_gen_dirs (which rmtree's gen/<test>/ when a single test runs) never
# deletes it.  The test reads it via the relative path data/<test>/data.txt
# from the build root, which is the CTest working directory.
file(MAKE_DIRECTORY "${CMAKE_BINARY_DIR}/data/gap_unit5_fortran_cpp_stream")
configure_file("${CMAKE_CURRENT_SOURCE_DIR}/data.txt"
               "${CMAKE_BINARY_DIR}/data/gap_unit5_fortran_cpp_stream/data.txt" COPYONLY)

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unit5_fortran_cpp_stream_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unit5_fortran_cpp_stream_cpp)

# ── 4) CTest — compare Fortran vs C++ output (run at the build root so
#        both executables see data/<test>/data.txt for unit 5) ────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unit5_fortran_cpp_stream"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unit5_fortran_cpp_stream" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unit5_fortran_cpp_stream" PROPERTIES
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
    ENVIRONMENT "CTEST_NAME=gap_unit5_fortran_cpp_stream;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
