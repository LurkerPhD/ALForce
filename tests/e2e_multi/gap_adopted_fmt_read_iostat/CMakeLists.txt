# gap_adopted_fmt_read_iostat — mixed-build formatted READ(IOSTAT=) on adopted unit.
#
# In a mixed Fortran+C++ build, when native Fortran opens a sequential
# formatted unit and converted C++ reads from it with a formatted READ such
# as `READ(u, '(A)', IOSTAT=ios) line`, `read_builder::_finish_body()` in
# `src/alforce/runtime/io.h` hits an early `return;` inside the adopted-unit
# branch (`if (!_info && unit_num != 0 && units().is_adopted_unit(unit_num))`).
#
# That early return skips `iostat_ptr.assign(...)` (and `iomsg_ptr` /
# `end_label` / `err_label`), leaving `ios` untouched at whatever stale value
# it previously held on a successful read (e.g. after a prior EOF read sets
# `ios = -1`, valid formatted reads keep `ios = -1` even though data is read).
# Note: EOF still sets `ios_eof < 0` on the `operator,` path, so `L1 IOS=-1`
# (vs Fortran `L1 IOS=0`) is the exact observed failure mode.
#
# Source: benchmark/032-openfast/openfast/modules/hydrodyn/src/WAMIT.f90
#         (UnW1=31 / UnW3=32 opened by gfortran NWTC_IO::OpenFInpFile;
#          converted WAMIT.cpp executes `READ(UnW1,'(A)',IOSTAT=Sttus) Line`
#          and `READ(UnW3,'(A)',IOSTAT=Sttus) Line` after prior EOF sets
#          Sttus=-1, leaving NInpWvDir=0 and HdroWvDir zero-length)
# Prod cycle: 062 (WAMIT.f90 — 5MW_MRSemi_DLL_WSt_WavesIrr fatal
#             "MRSemi.3 does not cover the wave heading of 0 deg", plus 6
#             other floating WAMIT regression tests failing with large diffs)
#
# Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce:   FAIL (C++ formatted read on adopted unit leaves IOSTAT stale)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 reader.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_adopted_fmt_read_iostat")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_adopted_fmt_read_iostat_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_adopted_fmt_read_iostat_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_adopted_fmt_read_iostat_${FC_COMPILER})

# ── 2) Convert target (pipeline — only reader.f90 → C++) ───────
alforce_add_convert(gap_adopted_fmt_read_iostat reader.f90)

# ── 3) C++ executable (driver.f90 native, reader.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_adopted_fmt_read_iostat_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_adopted_fmt_read_iostat_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_adopted_fmt_read_iostat_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_adopted_fmt_read_iostat_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_adopted_fmt_read_iostat_cpp
    f2c_gap_adopted_fmt_read_iostat_convert)
add_dependencies(all_cpp f2c_gap_adopted_fmt_read_iostat_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_adopted_fmt_read_iostat"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_adopted_fmt_read_iostat" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_adopted_fmt_read_iostat" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
