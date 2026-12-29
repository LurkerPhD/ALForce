# gap_adopted_stream_unformatted_io — mixed executable where native Fortran
# opens an unformatted STREAM file (ACCESS='STREAM', FORM='UNFORMATTED'),
# converted C++ writes/reads header scalars on the adopted unit, and native
# Fortran continues writing/reading payload bytes on the same unit.
#
# Reproduces OpenFAST bisect 028 (modules/openfast-library/src/FAST_Subs.f90,
# FAIL 5MW_OC3Mnpl_DLL_WTurb_WavesIrr_Restart:
#   FAST_UnPackTurbineType: Read data number 22549889024 expected 1):
#   - NWTC_IO::OpenBOutFile / OpenBInpFile (native Fortran) open the checkpoint
#     file with FORM='UNFORMATTED', ACCESS='STREAM'.
#   - FAST_Subs::FAST_CreateCheckpoint_T / FAST_RestoreFromCheckpoint_T
#     (converted C++) adopt that unit on their first unformatted WRITE / READ.
#   - UnitManager::_query_fortran_connection() never queries ACCESS=, and
#     UnitManager::_record_adopted_unit() hardcodes u.set_access("SEQUENTIAL").
#   - On WRITE: C++ treats the adopted stream unit as SEQUENTIAL, wrapping each
#     scalar in 4-byte record markers (52 bytes instead of 20) and buffering
#     them in UnitInfo::unf_buf instead of flushing and syncing position before
#     native Fortran writes its payload; the deferred flush on CLOSE then
#     overwrites the start of Fortran's payload at offset 0.
#   - On READ: C++ also treats the adopted stream unit as SEQUENTIAL (reading
#     4-byte record markers), and even when is_stream is true, read_builder's
#     destructor still runs _skip_unformatted_record_body() when
#     _unformatted_rec_marker_read is set and fails to publish _pread_base back
#     to adopted_read_offset for unformatted stream reads.
#
# Fortran: PASS (exact 48-byte stream files and matching header/payload, all 4
#          configs: gfortran/ifort x i4/i8)
# alforce: DIFF/FAIL (wrong file size, clobbered payload, misaligned reads)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 io_helper.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_adopted_stream_unformatted_io")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_adopted_stream_unformatted_io_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_adopted_stream_unformatted_io_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_adopted_stream_unformatted_io_${FC_COMPILER})

# ── 2) Convert target (main.f90 -> main.cpp, io_helper.f90 stays native) ──
alforce_add_convert(gap_adopted_stream_unformatted_io main.f90 io_helper.f90)

# ── 3) Mixed C++/Fortran executable ────────────────────────────
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_adopted_stream_unformatted_io_cpp
    ${GENERATED_CPP} io_helper.f90)
set_target_properties(f2c_gap_adopted_stream_unformatted_io_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_adopted_stream_unformatted_io_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_adopted_stream_unformatted_io_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_adopted_stream_unformatted_io_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_adopted_stream_unformatted_io_cpp
    f2c_gap_adopted_stream_unformatted_io_convert)
add_dependencies(all_cpp f2c_gap_adopted_stream_unformatted_io_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_adopted_stream_unformatted_io"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_adopted_stream_unformatted_io" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_adopted_stream_unformatted_io" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
