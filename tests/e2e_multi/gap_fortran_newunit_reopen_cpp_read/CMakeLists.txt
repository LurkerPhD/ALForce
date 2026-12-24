# gap_fortran_newunit_reopen_cpp_read — mixed-build Fortran CLOSE + NEWUNIT reopen read by converted C++.
#
# In a mixed build where Fortran opens/closes files via OPEN(NEWUNIT=...) and
# converted C++ reads from the returned unit:
#   1. Fortran opens file A with NEWUNIT=u (gfortran assigns u = -10).
#   2. Converted C++ executes `f2c::read(u), ...`. UnitManager::get_fp(-10)
#      calls _sync_fortran_unit(-10), adopts file A's dup'd fd into units_[-10]
#      (is_open=true, is_adopted=true), records -10 in _sync_attempted_units,
#      and reads line 1 (advancing read_offset past line 1).
#   3. Fortran calls CLOSE(u). C++ UnitManager does not observe Fortran CLOSE.
#   4. Fortran opens file B with NEWUNIT=u (gfortran reuses u = -10).
#   5. Converted C++ executes `f2c::read(u), ...`. UnitManager::get_fp(-10)
#      hits the cached stale units_[-10] entry (is_open=true) immediately —
#      and _sync_fortran_unit also permanently gates on _sync_attempted_units —
#      so C++ reads file A's line 2 instead of file B's line 1.
#
# Source: benchmark/035-dftbplus/dftbplus/src/dftbp/api/api.F90 (getMaxAngFromSlakoFile)
#         + src/dftbp/common/file.F90 (openFile / closeFile using OPEN(newunit=...) / CLOSE)
# Prod cycle: src/dftbp/api/api.f90 (api_extcharges, api_extpot2, api_intcharges fail:
#             1st call O-O.skf returns maxAng=1 -> 'p', 2nd call H-H.skf reuses unit -10,
#             reads O-O.skf line 2, leaves nshells=0 -> maxAng=-1 -> Invalid orbital name ' ')
#
# Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce:   FAIL (mixed build: 2nd C++ read reads stale line 2 of file A instead of line 1 of file B)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 reader.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_fortran_newunit_reopen_cpp_read")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_fortran_newunit_reopen_cpp_read_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_fortran_newunit_reopen_cpp_read_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_fortran_newunit_reopen_cpp_read_${FC_COMPILER})

# ── 2) Convert target (pipeline — only reader.f90 → C++) ───────
alforce_add_convert(gap_fortran_newunit_reopen_cpp_read reader.f90)

# ── 3) C++ executable (driver.f90 native, reader.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_fortran_newunit_reopen_cpp_read_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_fortran_newunit_reopen_cpp_read_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_fortran_newunit_reopen_cpp_read_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_fortran_newunit_reopen_cpp_read_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_fortran_newunit_reopen_cpp_read_cpp
    f2c_gap_fortran_newunit_reopen_cpp_read_convert)
add_dependencies(all_cpp f2c_gap_fortran_newunit_reopen_cpp_read_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_fortran_newunit_reopen_cpp_read"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_fortran_newunit_reopen_cpp_read" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_fortran_newunit_reopen_cpp_read" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
