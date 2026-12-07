# gap_cpp_open_fortran_write — mixed-build unit-ownership gap (NASTRAN mds/dsocff)
#
# Fortran driver calls the converted C++ GAPOPN, which opens unit 8
# (ACCESS='DIRECT', FORM='UNFORMATTED', RECL=64) through f2c::open; a
# subsequent Fortran WRITE(8, REC=1) then fails because libgfortran does
# not know the unit — the connection is owned by the C++ UnitManager,
# not the Fortran runtime.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f gapopn.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cpp_open_fortran_write")
add_executable(f2c_gap_cpp_open_fortran_write_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cpp_open_fortran_write_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — gapopn.f) ─
alforce_add_convert(gap_cpp_open_fortran_write gapopn.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, gapopn.cpp is C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gapopn.cpp")
# No COMMON blocks in gapopn.f → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_cpp_open_fortran_write_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_cpp_open_fortran_write_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_cpp_open_fortran_write_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_cpp_open_fortran_write_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_cpp_open_fortran_write_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_cpp_open_fortran_write_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cpp_open_fortran_write"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cpp_open_fortran_write" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cpp_open_fortran_write" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_cpp_open_fortran_write;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
