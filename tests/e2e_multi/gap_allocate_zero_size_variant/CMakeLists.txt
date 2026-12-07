# gap_allocate_zero_size_variant — discriminating variant of
# gap_allocate_zero_size: zero-size ALLOCATE sizes come from run-time
# EXPRESSIONS (NROWS-NROWS, 2*NTERMS) and a zero second extent
# (CRS2(NROWS,0)), so a proxy fix keyed on a literal/constant 0 in
# lowering cannot pass — only the descriptor resize accepting total == 0
# handles all of them.
#
# Fortran:   PASS (all four arrays allocated; J_CRS passed size=0)
# alforce:   FAIL before fix (J_CRS/CRS/CRS2 stay unallocated ->
#            gfortran runtime error from the native consumer)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_alloc_main.f90 gap_alloc_subr.f90 gap_use_subr.f90 gap_alloc_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_allocate_zero_size_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_allocate_zero_size_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_allocate_zero_size_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_allocate_zero_size_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 4 files) ─────────────────
alforce_add_convert(gap_allocate_zero_size_variant ${FORT_SRCS})

# ── 3) C++ executable (module + callers native, gap_alloc_subr.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/gap_alloc_subr.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_allocate_zero_size_variant_cpp
    ${GENERATED_CPP} gap_alloc_main.f90 gap_use_subr.f90 gap_alloc_mod.f90)
set_target_properties(f2c_gap_allocate_zero_size_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_allocate_zero_size_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_allocate_zero_size_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_allocate_zero_size_variant_cpp f2c_gap_allocate_zero_size_variant_convert)
add_dependencies(all_cpp f2c_gap_allocate_zero_size_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
# -fcheck=point reproduces the "Allocatable actual argument 'j_crs' is not
# allocated" runtime error on the native-Fortran sources of both executables
# (the converted .cpp is unaffected via COMPILE_LANGUAGE).
if(FC_COMPILER MATCHES "gfortran")
    target_compile_options(f2c_gap_allocate_zero_size_variant_${FC_COMPILER} PRIVATE
        $<$<COMPILE_LANGUAGE:Fortran>:-fcheck=point>)
    target_compile_options(f2c_gap_allocate_zero_size_variant_cpp PRIVATE
        $<$<COMPILE_LANGUAGE:Fortran>:-fcheck=point>)
endif()

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_allocate_zero_size_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_allocate_zero_size_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_allocate_zero_size_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
