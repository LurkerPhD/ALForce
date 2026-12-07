# gap_open_fortran_write_overwrite_variant — discriminating variant of
# gap_open_fortran_write_overwrite: the converted routine REWINDs after
# its first WRITE, so the Fortran driver's WRITE must continue from BOF.
# A proxy fix that only re-registers the Fortran connection with APPEND
# semantics (or fails to publish the REWIND) appends the Fortran line
# after the C++ line → read-back differs from pure Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f open_file.f90)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_open_fortran_write_overwrite_variant")
add_executable(f2c_gap_open_fortran_write_overwrite_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_open_fortran_write_overwrite_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — open_file.f90) ─
alforce_add_convert(gap_open_fortran_write_overwrite_variant open_file.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, open_file.cpp is C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/open_file.cpp")
# No COMMON blocks in open_file.f90 → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_open_fortran_write_overwrite_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_open_fortran_write_overwrite_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_open_fortran_write_overwrite_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_open_fortran_write_overwrite_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_open_fortran_write_overwrite_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_open_fortran_write_overwrite_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_open_fortran_write_overwrite_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_open_fortran_write_overwrite_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_open_fortran_write_overwrite_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_open_fortran_write_overwrite_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
