# gap_adopted_list_read_after_fmt — adopted Fortran unit where formatted
# READ (pread at adopted_read_offset) is followed by list-directed READ
# (std::getc on FILE*, ignoring _pread_base / adopted_read_offset).
#
# Reproduces DFTB+ cycle 073 (src/dftbp/type/oldskdata.f90, 8 FAILs:
# "Error in reading nint and cutoff"):
#   - src/dftbp/common/file.f90 stays native Fortran during incremental EDD
#     replacement and opens the SK file via OPEN(NEWUNIT=...).
#   - app/dftb+/dftbplus.cpp (PROGRAM) and oldskdata.cpp are converted in the
#     same session, so F2C_MIXED_BUILD is not defined while libgfortran is
#     linked.
#   - In toldskdata_readsplinerep, REWIND(fp) resets both kernel fd offset and
#     adopted_read_offset to 0.  Formatted READ(fp, '(A)') consumes lines via
#     pread64() up to 'Spline\n', updating adopted_read_offset and pushing it
#     via _gfortran_fseek_sub while leaving the kernel fd offset at 0.
#   - The following list-directed READ(fp, *) nint, cutoff initializes
#     _pread_base from _gfortran_ftell_i8_sub, but read_list_token() in
#     src/alforce/runtime/io.h reads via std::getc(fp) from kernel offset 0
#     ('0.02, 500, 2'), failing integer parse for nint; ~read_builder() then
#     overwrites adopted_read_offset with ftell(fp).
#   - Checking the second list-directed READ(fp, *) e1, e2 (line 291 of
#     oldskdata.f90) also guards against ~read_builder() clobbering
#     adopted_read_offset with stale ftell(fp) after the first list-directed
#     read.
#
# Fortran: PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce: FAIL (list-directed read sees line 1 '0.02, 500, 2' instead of '48 4.3')

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 opener.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_adopted_list_read_after_fmt")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_adopted_list_read_after_fmt_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_adopted_list_read_after_fmt_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_adopted_list_read_after_fmt_${FC_COMPILER})

# ── 2) Convert target (main.f90 -> main.cpp, opener.f90 stays native) ──
alforce_add_convert(gap_adopted_list_read_after_fmt main.f90 opener.f90)

# ── 3) Mixed C++/Fortran executable ────────────────────────────
# Mirror DFTB+: converted PROGRAM + reader linked with native opener.f90.o
# and the Fortran runtime (no module, so F2C_MIXED_BUILD is omitted).
set(GENERATED_CPP "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_adopted_list_read_after_fmt_cpp
    ${GENERATED_CPP} opener.f90)
set_target_properties(f2c_gap_adopted_list_read_after_fmt_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE CXX)
target_include_directories(f2c_gap_adopted_list_read_after_fmt_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
if(FC_COMPILER MATCHES "ifort")
    target_link_libraries(f2c_gap_adopted_list_read_after_fmt_cpp PRIVATE
        m ifcore ${F2C_BLAS_LINK_FLAGS})
else()
    target_link_libraries(f2c_gap_adopted_list_read_after_fmt_cpp PRIVATE
        m gfortran ${F2C_BLAS_LINK_FLAGS})
endif()
add_dependencies(f2c_gap_adopted_list_read_after_fmt_cpp
    f2c_gap_adopted_list_read_after_fmt_convert)
add_dependencies(all_cpp f2c_gap_adopted_list_read_after_fmt_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_adopted_list_read_after_fmt"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_adopted_list_read_after_fmt" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_adopted_list_read_after_fmt" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
