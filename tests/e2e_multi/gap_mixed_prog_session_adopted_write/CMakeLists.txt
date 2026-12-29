# gap_mixed_prog_session_adopted_write — mixed executable where the PROGRAM
# unit is converted to C++ without F2C_MIXED_BUILD while native Fortran opens
# the output unit and interleaves ADVANCE='NO' writes with C++ formatted writes.
#
# Reproduces OpenFAST bisect 010 (modules/beamdyn/src/Driver_Beam_Subs.f90,
# FAIL bd_5MW_dynamic: inhomogeneous array shape when parsing bd_driver.out):
#   - OpenFAST's whole-project cpp_candidates session converts PROGRAM units
#     with has_native_external_modules=False, so EmitPass omits
#     #define F2C_MIXED_BUILD from Driver_Beam_Subs.cpp.
#   - During incremental replacement, NWTC_IO.f90 stays native Fortran and
#     opens OutUnit via OpenFOutFile and writes non-advancing chunks via
#     WrFileNR / WrR8AryFileNR, while Driver_Beam_Subs.cpp interleaves
#     f2c::write(outunit, "(/,A)") and f2c::write(outunit, "()", f2c::literal).
#   - When F2C_MIXED_BUILD is undefined on an adopted Fortran unit:
#     1) f2c_sync_position_from_fortran() returns immediately without flushing
#        the Fortran runtime buffer before C++ writes.
#     2) write(unit, fmt, literal_write_tag) takes the fmt_append_pos >= 0
#        fast path in its else branch (adopted units), skipping both pre-write
#        Fortran flush and post-write sync_position_to_fortran.
#     3) write_builder::~write_builder() also enters the deferred fast path
#        via _unit_info() once fmt_append_pos >= 0, skipping fflush and
#        sync_position_to_fortran on subsequent data-carrying writes.
#   - Fortran's buffered writes then flush at a stale offset / after C++
#     newlines, clobbering blank lines and merging rows onto giant lines.
#
# Fortran: PASS (9 lines in exact order, all 4 configs: gfortran/ifort x i4/i8)
# alforce: DIFF (clobbered blank lines and reordered/merged Fortran+C++ output)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 io_helper.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_prog_session_adopted_write")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_prog_session_adopted_write_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_prog_session_adopted_write_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_prog_session_adopted_write_${FC_COMPILER})

# ── 2) Convert target (main.f90 -> main.cpp, io_helper.f90 stays native) ──
alforce_add_convert(gap_mixed_prog_session_adopted_write main.f90 io_helper.f90)

# ── 3) Mixed C++/Fortran executable ────────────────────────────
# Mirror OpenFAST: converted PROGRAM + writer linked with native io_helper.f90.o
# and the Fortran runtime (no module, so F2C_MIXED_BUILD is omitted).
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_prog_session_adopted_write_cpp
    ${GENERATED_CPP} io_helper.f90)
set_target_properties(f2c_gap_mixed_prog_session_adopted_write_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_mixed_prog_session_adopted_write_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_mixed_prog_session_adopted_write_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_mixed_prog_session_adopted_write_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_mixed_prog_session_adopted_write_cpp
    f2c_gap_mixed_prog_session_adopted_write_convert)
add_dependencies(all_cpp f2c_gap_mixed_prog_session_adopted_write_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_prog_session_adopted_write"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_prog_session_adopted_write" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_prog_session_adopted_write" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
