# gap_cpp_open_stream_fortran_io — mixed executable where converted C++
# (in a converted-PROGRAM session without F2C_MIXED_BUILD) opens an unformatted
# STREAM file (ACCESS='STREAM', FORM='UNFORMATTED'), writes/reads header scalars,
# and native Fortran continues with INQUIRE(POS=), WRITE, WRITE(POS=), and READ
# on the same unit.
#
# Reproduces OpenFAST bisect 130 (modules/nwtc-library/src/NWTC_IO.f90,
# FAIL 5MW_OC3Mnpl_DLL_WTurb_WavesIrr_Restart:
#   FAST_RestoreFromCheckpoint_Tary:invalid value of t_initial.
#   FAST_RestoreFromCheckpoint_Tary:invalid value of NumTurbines.):
#   - OpenFAST's whole-project cpp_candidates session converts PROGRAM units
#     (FAST_Prog.f90) with has_native_external_modules=False, so EmitPass omits
#     #define F2C_MIXED_BUILD from NWTC_IO.cpp and FAST_Subs.cpp.
#   - During incremental replacement, NWTC_IO.cpp (OpenBOutFile / OpenBInpFile)
#     and FAST_Subs.cpp (FAST_CreateCheckpoint_T / FAST_RestoreFromCheckpoint_T)
#     run in C++, while ModReg.f90 (InitRegFile / RegPack / CloseRegFile /
#     OpenRegFile / RegUnpack) stays native Fortran linked with libgfortran.
#   - Two compounding bugs break C++-opened STREAM handoff to native Fortran:
#     1) UnitManager::open_unit() calls register_with_fortran_runtime() via weak
#        symbols (creating a live second connection in the Fortran runtime at
#        offset 0 / POS=1), yet gates `units_[unit].registered_with_fortran = true`
#        behind `#if defined(F2C_MIXED_BUILD)`.  With F2C_MIXED_BUILD undefined,
#        registered_with_fortran stays false, so neither write_builder's
#        sync_position_to_fortran() nor read_builder's sync_read_position_to_fortran()
#        ever runs.
#     2) Even when registered_with_fortran is true on gfortran,
#        sync_position_to_fortran() calls sync_fortran_runtime_connection(unit, pos),
#        which closes+reopens the STREAM unit and calls
#        f2c_sync_fortran_logical_position() (_gfortran_fseek_sub) instead of
#        f2c_sync_fortran_stream_position().  Because _gfortran_fseek_sub does not
#        update libgfortran's gfc_unit::strm_pos, INQUIRE(POS=off) still returns 1
#        and native Fortran WRITE overwrites the C++ header from offset 0.
#
# Fortran: PASS (P1_OFF=21, P1_SIZE=48, matching header/payload in Phases 2 & 3,
#          all 4 configs: gfortran/ifort x i4/i8)
# alforce: DIFF (P1_OFF=1, P1_SIZE=28, overwritten header, misaligned reads)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 io_helper.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_cpp_open_stream_fortran_io")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_cpp_open_stream_fortran_io_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_cpp_open_stream_fortran_io_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_cpp_open_stream_fortran_io_${FC_COMPILER})

# ── 2) Convert target (main.f90 -> main.cpp, io_helper.f90 stays native) ──
alforce_add_convert(gap_cpp_open_stream_fortran_io main.f90 io_helper.f90)

# ── 3) Mixed C++/Fortran executable ────────────────────────────
# Mirror OpenFAST: converted PROGRAM + STREAM opener/header I/O linked with
# native io_helper.f90.o and the Fortran runtime (no module -> no F2C_MIXED_BUILD).
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_cpp_open_stream_fortran_io_cpp
    ${GENERATED_CPP} io_helper.f90)
set_target_properties(f2c_gap_cpp_open_stream_fortran_io_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_cpp_open_stream_fortran_io_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_cpp_open_stream_fortran_io_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_cpp_open_stream_fortran_io_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_cpp_open_stream_fortran_io_cpp
    f2c_gap_cpp_open_stream_fortran_io_convert)
add_dependencies(all_cpp f2c_gap_cpp_open_stream_fortran_io_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_cpp_open_stream_fortran_io"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_cpp_open_stream_fortran_io" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_cpp_open_stream_fortran_io" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
