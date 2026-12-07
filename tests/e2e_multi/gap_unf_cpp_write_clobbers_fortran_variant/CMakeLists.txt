# gap_unf_cpp_write_clobbers_fortran_variant — two interleaved native-Fortran
# write sections between converted C++ writes on the same sequential-
# unformatted unit.  Strengthens the gap fix: a per-instance special case
# (e.g. only re-anchoring the C++ buffer the FIRST time it sees a position
# divergence) would fix the base test but still clobber a SECOND Fortran
# write section.
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f writerbe3.f writerbar3.f writerbe2.f writerbar2.f fileclose.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_cpp_write_clobbers_fortran_variant")
add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, writerbe2.f,
#       writerbar2.f, fileclose.f) ──
alforce_add_convert(gap_unf_cpp_write_clobbers_fortran_variant fileopen.f writerbe2.f writerbar2.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f, writerbe3.f, writerbar3.f are Fortran
#       entry, fileopen.cpp, writerbe2.cpp, writerbar2.cpp, fileclose.cpp
#       are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/writerbe2.cpp"
    "${GEN_DIR}/writerbar2.cpp"
    "${GEN_DIR}/fileclose.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_variant_cpp driver.f writerbe3.f writerbar3.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_cpp_write_clobbers_fortran_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_cpp_write_clobbers_fortran_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_unf_cpp_write_clobbers_fortran_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_cpp_write_clobbers_fortran_variant_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_cpp_write_clobbers_fortran_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_cpp_write_clobbers_fortran_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_cpp_write_clobbers_fortran_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
