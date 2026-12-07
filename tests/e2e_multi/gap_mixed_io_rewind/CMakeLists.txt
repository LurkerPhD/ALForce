# gap_mixed_io_rewind — Fortran REWIND after C++ f2c::read on the same unit.
#
# _adopt_fortran_fd adopts a Fortran-opened unit's fd via dup+fdopen sharing
# the kernel file offset.  When converted C++ then f2c::read()s the unit, the
# fd offset advances but the gfortran runtime's logical position stays at 0 —
# a later Fortran REWIND is a no-op (gfortran thinks it is already at the
# start), so every subsequent Fortran read starts mid-file.
#
# Mirrors MYSTRAN: IS_THIS_A_RESTART (converted) f2c::read()s IN1, then
# Fortran REWIND(IN1) fails to rewind → exec-control cards are lost and the
# run dies with ERROR 1011 NO CEND ENTRY (103_one_subcase.bdf, 21 diffs).
#
# driver.f90 stays native Fortran (OPEN / REWIND / READ); sub.f90 (CREAD)
# is converted to C++ and f2c::read()s unit 8.
#
# Fortran:   PASS (prints FIRST LINE = [SOL MODES])
# alforce:   FAIL before fix (FIRST LINE = [ECHO = NONE] — REWIND no-op)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_io_rewind")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_io_rewind_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_io_rewind_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_io_rewind_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_mixed_io_rewind sub.f90)

# ── 3) C++ executable (driver.f90 native, sub.cpp C++) ──────────
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_io_rewind_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_io_rewind_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_io_rewind_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_io_rewind_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_io_rewind_cpp f2c_gap_mixed_io_rewind_convert)
add_dependencies(all_cpp f2c_gap_mixed_io_rewind_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_io_rewind"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_io_rewind" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_io_rewind" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
