# gap_open_fortran_write_overwrite — mixed-build dual-fd overwrite gap
# (MYSTRAN UTIL/FILE_OPEN)
#
# Converted C++ routine opens a formatted SEQUENTIAL file (unit 8) and
# writes a line; the Fortran driver then keeps writing to the same unit.
# f2c::open registers a second connection with libgfortran, so the two
# runtimes own independent descriptors with independent offsets: the
# Fortran WRITE overwrites the C++ data from offset 0 (and f2c's
# ftruncate leaves a null-byte hole).  The read-back stdout differs
# between the pure-Fortran and mixed builds.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f open_file.f90)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_open_fortran_write_overwrite")
add_executable(f2c_gap_open_fortran_write_overwrite_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_open_fortran_write_overwrite_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — open_file.f90) ─
alforce_add_convert(gap_open_fortran_write_overwrite open_file.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, open_file.cpp is C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/open_file.cpp")
# No COMMON blocks in open_file.f90 → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_open_fortran_write_overwrite_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_open_fortran_write_overwrite_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_open_fortran_write_overwrite_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_open_fortran_write_overwrite_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_open_fortran_write_overwrite_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_open_fortran_write_overwrite_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_open_fortran_write_overwrite"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_open_fortran_write_overwrite" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_open_fortran_write_overwrite" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_open_fortran_write_overwrite;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
