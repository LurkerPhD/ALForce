# gap_derived_alloc_component_uninit_variant — discriminating variant of
# gap_derived_alloc_component_uninit: the same runtime root cause (a
# derived-type array ALLOCATE must leave every element's ALLOCATABLE
# component in the unallocated state) triggered through a RANK-2 ALLOCATE
# instead of rank-1.
#
# A fix that special-cases the rank-1 ALLOCATE lowering shape (emitting
# zeroing statements only for the single-dimension module-variable target)
# passes the base test but fails here: ALLOCATE(ARR(5,4)) exercises the same
# runtime _resize_impl, and every element's component descriptor must still
# be left unallocated.  The root-cause fix lives in the runtime ALLOCATE
# implementation, not in per-shape lowering.
#
# Fortran:   PASS (ALLOCATED() reports FALSE after rank-2 derived-type
#                  ALLOCATE)
# alforce:   FAIL without the runtime fix (ALLOCATED() reads the garbage
#                  descriptor from the reused dirty heap block)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_alloc_component_uninit_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_alloc_component_uninit_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_alloc_component_uninit_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_alloc_component_uninit_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
alforce_add_convert(gap_derived_alloc_component_uninit_variant mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_alloc_component_uninit_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_derived_alloc_component_uninit_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_alloc_component_uninit_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_alloc_component_uninit_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_alloc_component_uninit_variant_cpp f2c_gap_derived_alloc_component_uninit_variant_convert)
add_dependencies(all_cpp f2c_gap_derived_alloc_component_uninit_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_alloc_component_uninit_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_alloc_component_uninit_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_alloc_component_uninit_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
