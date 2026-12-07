# gap_open_fortran_backspace_variant — discriminating variant of
# gap_open_fortran_backspace: NO BACKSPACE statement.  io_cpp.f90
# (converted to C++) OPENs unit 8 and READs one line; driver.f
# (native Fortran) continues with three interleaved READS.
# Pure-Fortran run prints LINE2/LINE3/LINE4; a proxy fix that only
# makes BACKSPACE pull the Fortran runtime position (but leaves the
# converted READ position unpublished) prints LINE1/LINE2/LINE3 —
# the first Fortran READ re-reads the line the C++ side consumed.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f io_cpp.f90)

# ── 1) Fortran executable (reference) ────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_open_fortran_backspace_variant")
add_executable(f2c_gap_open_fortran_backspace_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_open_fortran_backspace_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — io_cpp.f90 to C++) ─────────
alforce_add_convert(gap_open_fortran_backspace_variant io_cpp.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f Fortran, io_cpp.cpp C++) ─────
set(GENERATED_CPP
    "${GEN_DIR}/io_cpp.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_open_fortran_backspace_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_open_fortran_backspace_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_open_fortran_backspace_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_open_fortran_backspace_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_open_fortran_backspace_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_open_fortran_backspace_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_open_fortran_backspace_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_open_fortran_backspace_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_open_fortran_backspace_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_open_fortran_backspace_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
