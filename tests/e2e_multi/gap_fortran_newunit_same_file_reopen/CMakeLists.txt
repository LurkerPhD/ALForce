# gap_fortran_newunit_same_file_reopen — mixed-build Fortran CLOSE + NEWUNIT
# reopen of the SAME pathname (and delete+recreate of the same pathname) read
# by converted C++.
#
# Fortran:   PASS (all 4 configs: gfortran/ifort x i4/i8)
# alforce:   FAIL on gfortran (same-path reopen keeps stale read_offset;
#            delete+recreate keeps stale fd/inode)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 reader.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_fortran_newunit_same_file_reopen")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_fortran_newunit_same_file_reopen_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_fortran_newunit_same_file_reopen_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_fortran_newunit_same_file_reopen_${FC_COMPILER})

# ── 2) Convert target (pipeline — only reader.f90 → C++) ───────
alforce_add_convert(gap_fortran_newunit_same_file_reopen reader.f90)

# ── 3) C++ executable (driver.f90 native, reader.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/reader.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_fortran_newunit_same_file_reopen_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_fortran_newunit_same_file_reopen_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_fortran_newunit_same_file_reopen_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_fortran_newunit_same_file_reopen_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_fortran_newunit_same_file_reopen_cpp
    f2c_gap_fortran_newunit_same_file_reopen_convert)
add_dependencies(all_cpp f2c_gap_fortran_newunit_same_file_reopen_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_fortran_newunit_same_file_reopen"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_fortran_newunit_same_file_reopen" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_fortran_newunit_same_file_reopen" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
