# gap_derived_type_alloc_array_elem_variant — derived-type array element stride mismatch
# between converted C++ and native Fortran when the derived type contains
# ALLOCATABLE components.
#
# Extracted from benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_EIGRL.f90 (CRASHED on
# 103_three_subcases.bdf).
#
# Gap: alforce maps an ALLOCATABLE component of a derived type to
# f2c::arr<T> (32/40 bytes), but gfortran's allocatable component is a
# descriptor (64/88 bytes).  The C++ struct (296 bytes for EIG_PARAMS_TYPE)
# is therefore smaller than the Fortran type (440 bytes).  A converted
# subroutine indexing an allocatable array of that type writes element i>=2
# at stride sizeof(cpp struct) instead of the Fortran stride, corrupting the
# allocatable descriptor of element 1 → DEALLOCATE in the native Fortran
# caller crashes (free of a garbage pointer).
#
# Fortran:   PASS (prints P1_I=0 P2_I=42 P3_I=99, A1..A3=1,2,3)
# alforce:   FAIL (mixed build CRASHES at DEALLOCATE, SIGSEGV in free)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 mod.f90 sub.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_alloc_array_elem_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_alloc_array_elem_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_alloc_array_elem_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_alloc_array_elem_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
alforce_add_convert(gap_derived_type_alloc_array_elem_variant mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 is compiled natively in the mixed build (mirroring MODEL_STUF
#    in MYSTRAN, whose stem stays .f03) while sub.f90 is converted.
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_alloc_array_elem_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_derived_type_alloc_array_elem_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_alloc_array_elem_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_alloc_array_elem_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_alloc_array_elem_variant_cpp f2c_gap_derived_type_alloc_array_elem_variant_convert)
add_dependencies(all_cpp f2c_gap_derived_type_alloc_array_elem_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_alloc_array_elem_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_alloc_array_elem_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_alloc_array_elem_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
