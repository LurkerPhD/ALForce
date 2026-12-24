# gap_mixed_prog_session_read_loop — mixed executable where the PROGRAM unit
# is converted to C++ alongside the reader (no native external Fortran modules),
# while a Fortran file-opener subroutine stays native Fortran.
#
# Reproduces DFTB+ cycle 070 (src/dftbp/type/oldskdata.f90, 8 TIMEOUTs):
#   - app/dftb+/dftbplus.cpp.o (PROGRAM) and oldskdata.cpp.o were converted in
#     the same session, so emit_pass.py sets session_has_program=True and
#     has_native_external_modules=False and omits #define F2C_MIXED_BUILD.
#   - src/dftbp/common/file.f90 remained native Fortran during incremental EDD
#     replacement and opened the SK file via the gfortran runtime, linked with
#     -lgfortran.
#   - In runtime/unit_manager.h, f2c_sync_fortran_logical_position() is guarded
#     by #if !defined(F2C_MIXED_BUILD) return; #endif (no-op here), while
#     resync_adopted_read_offset() (called by read_builder::_init_pread_base())
#     calls _gfortran_ftell_i8_sub unconditionally.
#   - Each iteration of read(fd, "(A)", iostat=ierr) in parseHybridXcTag reads
#     byte offset 0 and never publishes the new offset back to the Fortran
#     runtime, so the next iteration resets read_offset back to 0 forever.
#
# Fortran: PASS (found=T, iters=3)
# alforce: FAIL (found=F, iters=10 — stuck reading offset 0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 opener.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_prog_session_read_loop")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_prog_session_read_loop_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_prog_session_read_loop_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_prog_session_read_loop_${FC_COMPILER})

# ── 2) Convert target (main.f90 -> main.cpp, opener.f90 stays native) ──
alforce_add_convert(gap_mixed_prog_session_read_loop main.f90 opener.f90)

# ── 3) Mixed C++/Fortran executable ────────────────────────────
# Link like DFTB+: C++ driver compiles main.cpp (contains PROGRAM -> MAIN__ +
# weak main) together with native Fortran opener.f90.o and -lgfortran so the
# Fortran runtime weak symbols (_gfortran_ftell_i8_sub, _gfortran_fseek_sub)
# resolve even though F2C_MIXED_BUILD is not defined in main.cpp.
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_prog_session_read_loop_cpp
    ${GENERATED_CPP} opener.f90)
set_target_properties(f2c_gap_mixed_prog_session_read_loop_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_mixed_prog_session_read_loop_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_mixed_prog_session_read_loop_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_mixed_prog_session_read_loop_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_mixed_prog_session_read_loop_cpp
    f2c_gap_mixed_prog_session_read_loop_convert)
add_dependencies(all_cpp f2c_gap_mixed_prog_session_read_loop_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_prog_session_read_loop"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_prog_session_read_loop" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_prog_session_read_loop" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
