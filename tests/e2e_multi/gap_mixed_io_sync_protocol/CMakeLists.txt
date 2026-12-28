# gap_mixed_io_sync_protocol — P1-2 verification test for unified mixed
# Fortran/C++ sequential I/O sync without private st_parameter_dt ABI structs.
#
# Covers:
#   1. Converted PROGRAM (!F2C_MIXED_BUILD) adopting a native Fortran-opened
#      ACTION='WRITE' sequential unit, interleaving native ADVANCE='NO' writes
#      with C++ literal-only WRITE(u,'()') and data-carrying WRITE(u,'(A)'),
#      followed by native CLOSE (must not emit spurious trailing newlines or
#      clobber lines).
#   2. Sequential REWIND + overwrite on an adopted unit (F2018 truncation
#      parity across gfortran and ifort).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 io_helper.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_io_sync_protocol")

add_executable(f2c_gap_mixed_io_sync_protocol_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_io_sync_protocol_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_io_sync_protocol_${FC_COMPILER})

alforce_add_convert(gap_mixed_io_sync_protocol main.f90 io_helper.f90)

set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_io_sync_protocol_cpp
    ${GENERATED_CPP} io_helper.f90)
set_target_properties(f2c_gap_mixed_io_sync_protocol_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_mixed_io_sync_protocol_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_mixed_io_sync_protocol_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_mixed_io_sync_protocol_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_mixed_io_sync_protocol_cpp
    f2c_gap_mixed_io_sync_protocol_convert)
add_dependencies(all_cpp f2c_gap_mixed_io_sync_protocol_cpp)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_io_sync_protocol"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_io_sync_protocol" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_io_sync_protocol" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
