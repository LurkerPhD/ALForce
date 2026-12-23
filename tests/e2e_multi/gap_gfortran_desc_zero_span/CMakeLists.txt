# gap_gfortran_desc_zero_span — gfortran allocatable descriptor with span=0
# and dtype.elem_len=sizeof(T) read from converted C++.
#
# Origin: dftbplus app/modes/modes.F90 (failing tests: C6H6_eigvec, C6H6_ir,
# C24O6H8_atoms, C24O6H8_select) reading modesToPlot and iMovedAtoms populated
# by native gfortran pack() in src/dftbp/io/hsdutils.F90:1890,1932.
#
# In src/alforce/runtime/fortran_descriptor.h, _elem_span() returns `span`
# directly without falling back to dtype.elem_len when span == 0, so
# _elem_ptr(flat_off) computes data + flat_off * 0 and every element access
# returns element 0.
#
# Fortran:   PASS (prints 2 3 4 and picked columns 21 22 31 32 41 42, PASS)
# alforce:   DIFF on gfortran (prints 2 2 2 and 21 22 21 22 21 22, FAIL)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_gfortran_desc_zero_span")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_gfortran_desc_zero_span_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_gfortran_desc_zero_span_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_gfortran_desc_zero_span_${FC_COMPILER})

# ── 2) Convert target (pipeline — only driver.f90 → C++) ───────
alforce_add_convert(gap_gfortran_desc_zero_span driver.f90)

# ── 3) C++ executable (mod.f90 native, driver.cpp C++) ─────────
# mod.f90 is compiled into both targets → separate .mod directories.
set(GENERATED_CPP "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_gfortran_desc_zero_span_cpp
    ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_gfortran_desc_zero_span_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_gfortran_desc_zero_span_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_gfortran_desc_zero_span_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_gfortran_desc_zero_span_cpp f2c_gap_gfortran_desc_zero_span_convert)
add_dependencies(all_cpp f2c_gap_gfortran_desc_zero_span_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_gfortran_desc_zero_span"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_gfortran_desc_zero_span" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_gfortran_desc_zero_span" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
