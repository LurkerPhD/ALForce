# gap_unf_stime_cpp_write_hole_variant — discriminating variant: the
# buffered-record flush is forced at a BACKSPACE sync point (not CLOSE),
# so a close-only anchor fix (fseeko the FILE* back to the buffer anchor
# inside close_unit) passes the base test but fails here: the BACKSPACE
# flush lands the records at the pulled position, leaving the zero hole,
# and READ_STIME returns 0.
#
# Same source trio as the base test (FILE_OPEN.f90 + WRITE_ENF_TO_L1O.f90
# + FILE_CLOSE.f90) plus a converted BACKSPACE (backstep.f) between the
# second write and the close.
#
# Pure-Fortran run: records land contiguously at offset 0, BACKSPACE
# repositions, CLOSE lands them, READ_STIME round-trips (GAP PASS).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f writeextra.f backstep.f fileclose.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_stime_cpp_write_hole_variant")
add_executable(f2c_gap_unf_stime_cpp_write_hole_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_stime_cpp_write_hole_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, writeextra.f,
#       backstep.f, fileclose.f) ──
alforce_add_convert(gap_unf_stime_cpp_write_hole_variant
    fileopen.f writeextra.f backstep.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, fileopen.cpp,
#       writeextra.cpp, backstep.cpp and fileclose.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/writeextra.cpp"
    "${GEN_DIR}/backstep.cpp"
    "${GEN_DIR}/fileclose.cpp")
# No COMMON blocks in any converted file → no common_blocks.cpp needed
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_unf_stime_cpp_write_hole_variant_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_stime_cpp_write_hole_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_stime_cpp_write_hole_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_stime_cpp_write_hole_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_unf_stime_cpp_write_hole_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_stime_cpp_write_hole_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_stime_cpp_write_hole_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_stime_cpp_write_hole_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_stime_cpp_write_hole_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
