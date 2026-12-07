# gap_allocate_zero_size — ALLOCATE of a size-0 allocatable module array.
#
# Mirror of MYSTRAN UTIL/ALLOCATE_SCR_CRS_MAT.f90: when SPARSE_MGG.f90
# (105_one_statsub.bdf) calls ALLOCATE_SCR_CRS_MAT('CRS1', NDOFG,
# NTERM_CRS1=0, ...), the Fortran code executes ALLOCATE(J_CRS1(0)) /
# ALLOCATE(CRS1(0)).  gfortran treats a size-0 ALLOCATE as success and the
# array as ALLOCATED (STAT=0, ALLOCATED=T, SIZE=0).  alforce lowers the
# ALLOCATE on the native-Fortran descriptor to fortran_array::resize(0),
# whose _resize_impl rejects `total <= 0` (returns 1, descriptor untouched)
# — so J_CRS/CRS stay NOT allocated and the native consumer aborts with
#   "Allocatable actual argument 'j_crs' is not allocated"
# (the exact CRASHED runtime error of 105_one_statsub.bdf).
#
# Fortran:   PASS (I_CRS/J_CRS/CRS all allocated; J_CRS passed size=0)
# alforce:   FAIL (J_CRS/CRS stay unallocated → gfortran runtime error)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_alloc_main.f90 gap_alloc_subr.f90 gap_use_subr.f90 gap_alloc_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_allocate_zero_size")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_allocate_zero_size_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_allocate_zero_size_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_allocate_zero_size_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 4 files) ─────────────────
alforce_add_convert(gap_allocate_zero_size ${FORT_SRCS})

# ── 3) C++ executable (module + callers native, gap_alloc_subr.cpp C++) ──
#    Only gap_alloc_subr.f90 is linked as C++ — the mixed-build shape that
#    makes its ALLOCATE touch the gfortran-owned module descriptor.
set(GENERATED_CPP "${GEN_DIR}/gap_alloc_subr.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_allocate_zero_size_cpp
    ${GENERATED_CPP} gap_alloc_main.f90 gap_use_subr.f90 gap_alloc_mod.f90)
set_target_properties(f2c_gap_allocate_zero_size_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_allocate_zero_size_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_allocate_zero_size_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_allocate_zero_size_cpp f2c_gap_allocate_zero_size_convert)
add_dependencies(all_cpp f2c_gap_allocate_zero_size_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
# MYSTRAN builds its native Fortran with -fcheck=all (CMakeLists.txt);
# the "Allocatable actual argument 'j_crs' is not allocated" runtime error
# that fires in the mixed build comes from the -fcheck=point subcheck
# (verified against gfortran 13.3: it fires for an ALLOCATABLE actual
# passed to an explicit-shape dummy whose bounds depend on other dummies,
# e.g. MATADD_SSS's J_C(NTERM_C)).  Reproduce it on both executables'
# native-Fortran sources (the converted .cpp is unaffected via the
# COMPILE_LANGUAGE generator expression).
if(FC_COMPILER MATCHES "gfortran")
    target_compile_options(f2c_gap_allocate_zero_size_${FC_COMPILER} PRIVATE
        $<$<COMPILE_LANGUAGE:Fortran>:-fcheck=point>)
    target_compile_options(f2c_gap_allocate_zero_size_cpp PRIVATE
        $<$<COMPILE_LANGUAGE:Fortran>:-fcheck=point>)
endif()

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_allocate_zero_size"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_allocate_zero_size" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_allocate_zero_size" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
