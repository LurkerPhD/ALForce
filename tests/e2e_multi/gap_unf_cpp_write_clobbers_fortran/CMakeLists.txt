# gap_unf_cpp_write_clobbers_fortran — mixed-build unformatted write
# clobber (MYSTRAN UTIL/FILE_OPEN.f90 + LK1/L1A-BD/BD_RBE3.f90 +
# LK1/L1A-BD/BD_RBE2.f90 + UTIL/FILE_CLOSE.f90)
#
# Fortran driver calls the converted C++ FILEOPEN (WRITE_STIME), then the
# native-FORTRAN WRITERBE3 writes RBE3 records, then the converted C++
# WRITERBE2 writes RBE2 records, then converted C++ FILECLOSE.  The C++
# STIME write lands in the C++ runtime's unformatted record buffer
# (anchored at offset 0); the native Fortran RBE3 records land at the
# Fortran runtime's logical position (offset 12).  When the C++ WRITERBE2
# / FILECLOSE flush the buffer (STIME + RBE2), they land at the anchor
# offset 0, clobbering the Fortran-written RBE3 records — so the first
# rigid-element RTYPE read back is "RBE2" instead of "RBE3", the
# production failure being *ERROR 1329 in TSET_PROC_FOR_RIGELS
# (vic/9/S30 node-surface coupling RBE3 25.bdf — 21 diffs).
#
# Distinct from gap_cpp_open_fortran_write (DIRECT access: C++ opens,
# then a native Fortran WRITE fails because libgfortran doesn't know the
# unit): here both sides WRITE successfully to the same SEQUENTIAL-
# UNFORMATTED unit, and the C++ buffer flush overwrites the Fortran
# records already on disk.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f writerbe3.f writerbe2.f fileclose.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_cpp_write_clobbers_fortran")
add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, writerbe2.f,
#       fileclose.f) ──
alforce_add_convert(gap_unf_cpp_write_clobbers_fortran fileopen.f writerbe2.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f and writerbe3.f are Fortran entry,
#       fileopen.cpp, writerbe2.cpp and fileclose.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/writerbe2.cpp"
    "${GEN_DIR}/fileclose.cpp")
# No COMMON blocks in any converted file → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + Fortran writerbe3 + C++ converted code: mixed build
add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_cpp driver.f writerbe3.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_cpp_write_clobbers_fortran_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_unf_cpp_write_clobbers_fortran_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unf_cpp_write_clobbers_fortran_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_cpp_write_clobbers_fortran_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_cpp_write_clobbers_fortran"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_cpp_write_clobbers_fortran" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_cpp_write_clobbers_fortran" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
