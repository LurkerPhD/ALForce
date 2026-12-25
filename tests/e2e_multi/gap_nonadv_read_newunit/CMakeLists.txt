# gap_nonadv_read_newunit — mixed-build non-advancing READ with SIZE= on Fortran NEWUNIT=.
#
# In a mixed gfortran+C++ build, native Fortran `OPEN(NEWUNIT=u, ...)` assigns
# a negative unit number (e.g., `u = -10` under gfortran). When converted C++
# executes `READ(u, '(a)', ADVANCE='NO', IOSTAT=ios, SIZE=nread) buf`,
# `f2c::read_builder::_finish_nonadv()` (`src/alforce/runtime/io.h:2160`)
# returns immediately because it guards on `unit_num <= 0` instead of
# `unit_num == 0`:
#
#     if (!_adv_no || unit_num <= 0) return;
#
# As a result, `size_out.assign(consumed)` is never executed (leaving `nread`
# untouched at -99, or 0 in `TLineReader_readLine`), and `_finish_nonadv()`
# skips publishing `nonadv_pending` / `_eor_cond`. In DFTB+ `linereader`,
# `nReadChars` stays 0 so every line read from `dftb_in.hsd` returns empty.
#
# Source: benchmark/035-dftbplus/dftbplus/src/dftbp/io/linereader.F90
#         + src/dftbp/io/hsdparser.F90 (`openFile(..., access='stream')`)
#         + src/dftbp/common/file.F90 (`open(newunit=this%unit, ...)`)
# Prod cycle: src/dftbp/io/linereader.f90 (bisect_logs/162.log — 8 DFTB+ tests
#             failed with "Missing child: Geometry" on empty parsed HSD input)
#
# Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce:   FAIL (SIZE= is not assigned on negative NEWUNIT= connection)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 reader.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_nonadv_read_newunit")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_nonadv_read_newunit_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_nonadv_read_newunit_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_nonadv_read_newunit_${FC_COMPILER})

# ── 2) Convert target (pipeline — only reader.f90 → C++) ───────
alforce_add_convert(gap_nonadv_read_newunit reader.f90)

# ── 3) C++ executable (driver.f90 native, reader.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_nonadv_read_newunit_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_nonadv_read_newunit_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_nonadv_read_newunit_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_nonadv_read_newunit_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_nonadv_read_newunit_cpp
    f2c_gap_nonadv_read_newunit_convert)
add_dependencies(all_cpp f2c_gap_nonadv_read_newunit_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_nonadv_read_newunit"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_nonadv_read_newunit" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_nonadv_read_newunit" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
