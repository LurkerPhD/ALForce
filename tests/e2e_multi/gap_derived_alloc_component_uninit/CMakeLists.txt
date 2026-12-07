# gap_derived_alloc_component_uninit — derived-type array ALLOCATE must leave
# the element's ALLOCATABLE component in the unallocated state.
# Source: benchmarks/MYSTRAN/Source/UTIL/ALLOCATE_MODEL_STUF.f90
# Prod cycle: UTIL/ALLOCATE_MODEL_STUF   Failure: CRASHED 103_three_subcases.bdf
# Root cause: ALLOCATE(EIG_PARAMS(LSUB),STAT=IERR) is lowered to
# `ierr = eig_params.resize(lsub);` — fortran_array::_resize_impl allocates
# the element block with std::malloc and never zeroes the per-element
# ALLOCATABLE component descriptors.  gfortran's native ALLOCATE writes the
# unallocated marker (data=NULL) into each component descriptor; malloc
# leaves the reused heap block's bytes, so with a block larger than glibc's
# 1032-byte tcache limit (EIG_PARAMS: 3*440=1320) the component data field
# reads as garbage (non-NULL).  LINK4 then sees
# f2c::allocated(eig_params(cur_isub).eigen_val) == TRUE and calls
# deallocate() -> free(garbage) -> SIGSEGV.
#
# sub.f90 converted; mod.f90 + driver.f90 native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_alloc_component_uninit")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_alloc_component_uninit_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_alloc_component_uninit_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_alloc_component_uninit_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
#    mod.f90 is passed so the pipeline can resolve sub.f90's USE statement,
#    but in the C++ executable below mod.f90 is compiled NATIVELY (mirroring
#    MODEL_STUF.f03 staying .f90 while ALLOCATE_MODEL_STUF.cpp is C++).
alforce_add_convert(gap_derived_alloc_component_uninit mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_alloc_component_uninit_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_derived_alloc_component_uninit_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_alloc_component_uninit_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_alloc_component_uninit_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_alloc_component_uninit_cpp f2c_gap_derived_alloc_component_uninit_convert)
add_dependencies(all_cpp f2c_gap_derived_alloc_component_uninit_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_alloc_component_uninit"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_alloc_component_uninit" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_alloc_component_uninit" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
