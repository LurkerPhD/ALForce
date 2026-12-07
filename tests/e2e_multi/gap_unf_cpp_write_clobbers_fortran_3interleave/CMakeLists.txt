# gap_unf_cpp_write_clobbers_fortran_3interleave — THREE interleaved
# native-Fortran write sections between converted C++ writes on the same
# sequential-unformatted unit.  Strengthens the gap fix: a fix that only
# re-anchors the C++ buffer a BOUNDED number of times (e.g. only the first
# divergence, or the first two) would fix the base/2-interleave tests but
# still clobber the THIRD native-Fortran write section.
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f fileopen.f writerbe3.f writerbar3.f writeqbe3.f writerbe2.f writerbar2.f writeqbe2.f fileclose.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_unf_cpp_write_clobbers_fortran_3interleave")
add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert targets (pipeline — fileopen.f, writerbe2.f,
#       writerbar2.f, writeqbe2.f, fileclose.f) ──
alforce_add_convert(gap_unf_cpp_write_clobbers_fortran_3interleave fileopen.f writerbe2.f writerbar2.f writeqbe2.f fileclose.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f, writerbe3.f, writerbar3.f, writeqbe3.f are
#       Fortran entry, fileopen.cpp, writerbe2.cpp, writerbar2.cpp,
#       writeqbe2.cpp, fileclose.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/fileopen.cpp"
    "${GEN_DIR}/writerbe2.cpp"
    "${GEN_DIR}/writerbar2.cpp"
    "${GEN_DIR}/writeqbe2.cpp"
    "${GEN_DIR}/fileclose.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_cpp driver.f writerbe3.f writerbar3.f writeqbe3.f ${GENERATED_CPP})
set_target_properties(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_unf_cpp_write_clobbers_fortran_3interleave_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_unf_cpp_write_clobbers_fortran_3interleave"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_unf_cpp_write_clobbers_fortran_3interleave" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_unf_cpp_write_clobbers_fortran_3interleave" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
