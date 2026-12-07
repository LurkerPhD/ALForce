# gap_unf_stime_roundtrip — mixed-build STIME-record overwrite (MYSTRAN
# UTIL/FILE_OPEN.f90 + UTIL/FILE_CLOSE.f90)
#
# Fortran driver calls the converted C++ FILEOPEN (WRITE_STIME) then a
# converted C++ FILECLOSE, mirroring the MYSTRAN LINK4 sequence: the
# C++ WRITE(UNIT) STIME lands in the C++ runtime's unformatted record
# buffer, the Fortran data WRITE accumulates in the gfortran buffer, and
# close_unit's flush order (C++ first, gfortran second on its own fd at
# offset 0) makes the gfortran flush overwrite the STIME record —
# READ_STIME then returns the data word and XTIME != STIME, the
# production failure being *ERROR 908: WRONG SYSTEM TIME STAMP in
# 103_one_subcase.bdf.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f fileclose.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_stime_roundtrip")
add_executable(f2c_gap_unf_stime_roundtrip_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_stime_roundtrip_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, fileclose.f) ─
alforce_add_convert(gap_unf_stime_roundtrip fileopen.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, fileopen.cpp and
#       fileclose.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/fileclose.cpp")
# No COMMON blocks in either converted file → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_unf_stime_roundtrip_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_stime_roundtrip_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_stime_roundtrip_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_stime_roundtrip_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unf_stime_roundtrip_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_stime_roundtrip_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_stime_roundtrip"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_stime_roundtrip" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_stime_roundtrip" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_unf_stime_roundtrip;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
