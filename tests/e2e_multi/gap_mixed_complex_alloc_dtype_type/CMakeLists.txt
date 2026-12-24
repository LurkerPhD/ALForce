# gap_mixed_complex_alloc_dtype_type — converted C++ producer allocates a
# rank-3 complex(8) allocatable array and passes its descriptor to a native
# Fortran subroutine that executes list-directed WRITE.
#
# Source: benchmark/035-dftbplus/dftbplus/src/dftbp/dftbplus/initprogram.F90
#         (allocates densityMatrix%deltaRhoInCplx in initprogram.cpp:5350)
#         and benchmark/035-dftbplus/dftbplus/src/dftbp/dftb/sccinit.F90:886
#         (native Fortran `write(fd%unit, *, iostat=iErr) densityMatrix%deltaRhoInCplx`)
# Prod cycle: src/dftbp/dftbplus/initprogram.f90 (bisect_logs/098.log)
#             FAIL app/dftb+/hybrid/periodic/Acene-kpts-matrix-restart-ascii:
#             "Internal Error: list_formatted_write(): Bad type"
# Root cause: In src/alforce/runtime/fortran_descriptor.h:682,
#             fortran_array<T, Rank>::_dtype_type_code() only maps bool (2),
#             integral (1), and floating-point (3), returning 0 (BT_UNKNOWN)
#             for complex structs (f2c_c8/f2c_c16) instead of 4 (BT_COMPLEX).
#             (Compare _gfc_bt_code at line 5256, which already maps f2c_c8
#             and f2c_c16 to 4.)  When libgfortran's list_formatted_write()
#             reads dtype.type == 0 from the C++-allocated descriptor, it
#             aborts with "Bad type".
#
# Fortran:   PASS (all 4 configs; prints PASS)
# alforce:   FAIL on gfortran (Internal Error: list_formatted_write(): Bad type)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 producer.f90 writer.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_complex_alloc_dtype_type")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_complex_alloc_dtype_type_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_complex_alloc_dtype_type_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_complex_alloc_dtype_type_${FC_COMPILER})

# ── 2) Convert target (pipeline — producer.f90 only) ───────────
alforce_add_convert(gap_mixed_complex_alloc_dtype_type ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + writer.f90 native Fortran, producer.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/producer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_complex_alloc_dtype_type_cpp
    driver.f90 ${GENERATED_CPP} writer.f90)
set_target_properties(f2c_gap_mixed_complex_alloc_dtype_type_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_complex_alloc_dtype_type_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_complex_alloc_dtype_type_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_complex_alloc_dtype_type_cpp f2c_gap_mixed_complex_alloc_dtype_type_convert)
add_dependencies(all_cpp f2c_gap_mixed_complex_alloc_dtype_type_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_complex_alloc_dtype_type"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_complex_alloc_dtype_type" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_complex_alloc_dtype_type" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
