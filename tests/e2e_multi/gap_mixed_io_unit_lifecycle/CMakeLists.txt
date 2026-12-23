# gap_mixed_io_unit_lifecycle — mixed-build test covering:
# 1. Delete + recreate same filename + NEWUNIT reopen read by converted C++
# 2. C++ CLOSE(newunit, STATUS='DELETE', IOSTAT=ios) before any C++ I/O
# 3. Duplicate CLOSE(pos_unit, STATUS='DELETE', IOSTAT=ios) after KEEP
# 4. Interleaved Fortran/C++ READ + BACKSPACE + READ on a NEWUNIT
# 5. Interleaved Fortran/C++ WRITE + REWIND + READ on a C++-opened unit

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 cpp_ops.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_io_unit_lifecycle")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_io_unit_lifecycle_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_io_unit_lifecycle_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_io_unit_lifecycle_${FC_COMPILER})

# ── 2) Convert target (pipeline — only cpp_ops.f90 → C++) ───────
alforce_add_convert(gap_mixed_io_unit_lifecycle cpp_ops.f90)

# ── 3) C++ executable (driver.f90 native, cpp_ops.cpp C++) ──────
set(GENERATED_CPP "${GEN_DIR}/cpp_ops.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_io_unit_lifecycle_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_io_unit_lifecycle_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_io_unit_lifecycle_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_io_unit_lifecycle_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_io_unit_lifecycle_cpp
    f2c_gap_mixed_io_unit_lifecycle_convert)
add_dependencies(all_cpp f2c_gap_mixed_io_unit_lifecycle_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_io_unit_lifecycle"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_io_unit_lifecycle" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_io_unit_lifecycle" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
