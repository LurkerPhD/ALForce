# gap_unf_stime_cpp_write_hole — mixed-build STIME-record offset hole
# (MYSTRAN UTIL/FILE_OPEN.f90 + LK1/L1B/WRITE_ENF_TO_L1O.f90)
#
# Fortran driver calls the converted C++ FILEOPEN (WRITE_STIME), then
# the converted C++ WRITEEXTRA writes a second unformatted record on the
# still-open unit, then FILEOPEN (READ_STIME) reopens and reads the
# STIME record back.  The C++ STIME write lands in the C++ runtime's
# unformatted record buffer and publishes logical position 12 to the
# Fortran runtime; the second C++ write pulls that position back into
# the C++ FILE* (fseeko to 12), so the buffered records flush at offset
# 12 — leaving a 12-byte zero hole at offset 0 — and READ_STIME returns
# 0 (XTIME != STIME), the production failure being *ERROR 908: WRONG
# SYSTEM TIME STAMP in 103_one_subcase.bdf (L1O file).
#
# Distinct from gap_unf_stime_roundtrip (FILE_CLOSE flush-order
# overwrite via a Fortran data WRITE): here BOTH writes are converted
# C++, there is no FILECLOSE between them, and the hole is caused by the
# C++-to-Fortran position publish / pull round trip on the buffer.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f writeextra.f fileclose.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_stime_cpp_write_hole")
add_executable(f2c_gap_unf_stime_cpp_write_hole_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_stime_cpp_write_hole_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, writeextra.f,
#       fileclose.f) ──
alforce_add_convert(gap_unf_stime_cpp_write_hole fileopen.f writeextra.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, fileopen.cpp,
#       writeextra.cpp and fileclose.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/writeextra.cpp"
    "${GEN_DIR}/fileclose.cpp")
# No COMMON blocks in either converted file → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_unf_stime_cpp_write_hole_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_stime_cpp_write_hole_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_stime_cpp_write_hole_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_stime_cpp_write_hole_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unf_stime_cpp_write_hole_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_stime_cpp_write_hole_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_stime_cpp_write_hole"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_stime_cpp_write_hole" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_stime_cpp_write_hole" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
