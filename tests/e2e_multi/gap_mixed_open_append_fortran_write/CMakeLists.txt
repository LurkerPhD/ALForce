# gap_mixed_open_append_fortran_write — mixed C++ OPEN(NEWUNIT=, POSITION='APPEND') + Fortran WRITE overwrites file
# Source: benchmark/035-dftbplus/dftbplus/src/dftbp/derivs/perturb.F90 (dxAtom line 2366, dxExtCharges)
# Prod cycle: src/dftbp/derivs/perturb.f90
# Failure: FAIL app/dftb+/derivatives/H2Oext_subranges (dqdx missing from autotest.tag)
# Root cause: src/alforce/runtime/unit_manager.h UnitManager::open_unit calls
# register_with_fortran_runtime without forwarding the POSITION= specifier
# (neither F2C_IOPARM_OPEN_HAS_POSITION/op.position for gfortran nor the
# position keyword descriptor for ifort).  The converted C++ OPEN seeks only
# the C++ FILE*, while the Fortran runtime opens the unit at offset 0.  A
# subsequent native Fortran WRITE on that unit overwrites and truncates the
# earlier content written by the first append call (dqdxext clobbered dqdx).
#
# driver.f90 (native Fortran) creates an empty file, calls append_tag twice
# (opener.f90, converted to C++), then reads back the file and checks that
# both records are preserved in order.  writer.f90 (native Fortran) writes
# each record using the unit returned by NEWUNIT=.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 opener.f90 writer.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_open_append_fortran_write")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_open_append_fortran_write_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_open_append_fortran_write_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_open_append_fortran_write_${FC_COMPILER})

# ── 2) Convert target (pipeline — only opener.f90 → C++) ───────
alforce_add_convert(gap_mixed_open_append_fortran_write opener.f90)

# ── 3) C++ executable (driver.f90 + writer.f90 native, opener.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/opener.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_open_append_fortran_write_cpp
    driver.f90 writer.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_open_append_fortran_write_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_open_append_fortran_write_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_open_append_fortran_write_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_open_append_fortran_write_cpp
    f2c_gap_mixed_open_append_fortran_write_convert)
add_dependencies(all_cpp f2c_gap_mixed_open_append_fortran_write_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_open_append_fortran_write"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_open_append_fortran_write" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_open_append_fortran_write" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
