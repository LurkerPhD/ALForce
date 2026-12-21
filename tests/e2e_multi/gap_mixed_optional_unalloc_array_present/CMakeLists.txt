# gap_mixed_optional_unalloc_array_present — native Fortran caller vs
# converted C++ callee with an OPTIONAL assumed-shape array dummy argument
# receiving an unallocated allocatable actual argument.
#
# Source: benchmark/028-tblite/tblite/build/_deps/s-dftd3-src/src/dftd3/damping/z.f90
#         (called from dftd3_disp::get_dispersion_atomic_v2 in disp.f90:164)
# Prod cycle: build/_deps/s-dftd3-src/src/dftd3/damping/z.f90
#             CRASHED s-dftd3/param (SIGSEGV in get_dispersion_derivs, suite exited 8)
#             CRASHED s-dftd3/dftd3 (PBE-D3(Z)), s-dftd3/partition (dispersion)
#
# Fortran:   PASS (all 4 configs; prints RESULT: 0 1)
# alforce:   FAIL (present_(_p_a) returns true for non-null descriptor with data == nullptr)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 callee.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_optional_unalloc_array_present")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_optional_unalloc_array_present_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_optional_unalloc_array_present_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_optional_unalloc_array_present_${FC_COMPILER})

# ── 2) Convert target (pipeline — callee.f90 only) ─────────────
alforce_add_convert(gap_mixed_optional_unalloc_array_present ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 native Fortran, callee.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_optional_unalloc_array_present_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_mixed_optional_unalloc_array_present_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_optional_unalloc_array_present_cpp PRIVATE
    "${GEN_DIR}/mod_ref" "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_optional_unalloc_array_present_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_optional_unalloc_array_present_cpp
    f2c_gap_mixed_optional_unalloc_array_present_convert
    f2c_gap_mixed_optional_unalloc_array_present_${FC_COMPILER})
add_dependencies(all_cpp f2c_gap_mixed_optional_unalloc_array_present_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_optional_unalloc_array_present"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_optional_unalloc_array_present" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_optional_unalloc_array_present" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
