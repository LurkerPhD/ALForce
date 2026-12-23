# gap_fortran_newunit_cpp_read — mixed-build native Fortran OPEN(NEWUNIT=) read by converted C++.
#
# In a mixed gfortran+C++ build, native Fortran OPEN(NEWUNIT=u, ...) assigns
# u = -10 for the first newunit connection.  Converted C++ then executes
# `f2c::read(u).iostat(ios)` which calls `f2c_sync_position_from_fortran(-10)`
# and `UnitManager::get_transfer_fp(-10, true)`.
#
# Because `src/alforce/runtime/unit_manager.h:506` defines
# `internal_unit_number = -10` for gfortran, `get_transfer_fp(-10, true)`
# unconditionally intercepts unit -10 as a defined-I/O internal file frame
# and returns `internal_io_transfer_fp(-10)` (nullptr outside any active
# internal_io_frame) without ever calling `get_fp(-10)` to adopt the native
# Fortran connection.  `f2c::read` then fails with iostat = -1 and leaves
# the target array unread.
#
# Note: `src/alforce/runtime/unit_manager.h` and `io.h` also gate adopted-unit
# tracking on `unit_num > 0` in several places (e.g. `io.h:2250, 2755, 4921`),
# which affects negative NEWUNIT numbers in general.
#
# Source: benchmark/035-dftbplus/dftbplus/app/modes/initmodes.F90 (`read(file%unit, *, iostat=iErr) dynMatrix`)
#         + src/dftbp/common/file.F90 (`open(newunit=this%unit, ...)`)
# Prod cycle: app/modes/initmodes.f90 (CRASHED: app/modes/C24O6H8_extfile —
#             "Error during direct reading 'hessian.out'.", file.unit=-10, ierr=-1)
#
# Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce:   FAIL (gfortran mixed build: C++ read fails with ios=-1 on unit -10)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 reader.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_fortran_newunit_cpp_read")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_fortran_newunit_cpp_read_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_fortran_newunit_cpp_read_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_fortran_newunit_cpp_read_${FC_COMPILER})

# ── 2) Convert target (pipeline — only reader.f90 → C++) ───────
alforce_add_convert(gap_fortran_newunit_cpp_read reader.f90)

# ── 3) C++ executable (driver.f90 native, reader.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_fortran_newunit_cpp_read_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_fortran_newunit_cpp_read_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_fortran_newunit_cpp_read_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_fortran_newunit_cpp_read_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_fortran_newunit_cpp_read_cpp
    f2c_gap_fortran_newunit_cpp_read_convert)
add_dependencies(all_cpp f2c_gap_fortran_newunit_cpp_read_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_fortran_newunit_cpp_read"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_fortran_newunit_cpp_read" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_fortran_newunit_cpp_read" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
