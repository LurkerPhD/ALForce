# gap_derived_dtype_array_stride — derived-type array stride across the
# Fortran/C++ boundary.
#
# Mirror of MYSTRAN 103_three_subcases.bdf (CRASHED): the native module
# owns a derived-type array whose element type has ALLOCATABLE components
# (MODEL_STUF's EIG_PARAMS(:) / EIG_PARAMS_TYPE).  gfortran sizes each
# allocatable component descriptor at 72 bytes; the alforce-generated
# header models them as f2c::arr (32 bytes), so the C++ struct is 296 bytes
# while the native element stride is 440.  f2c::fortran_array::operator()
# indexes with sizeof(T), so converted SET_ARR writing ARR(I_SUB) for
# I_SUB=2 lands at base+296 — inside Fortran element 1's allocatable
# descriptor — clobbering it; the native reader then sees a corrupted
# descriptor (LINK4's DEALLOCATE-of-garbage free() SIGSEGV).
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (C++ clobbers ARR(1)%DATA descriptor → CHECK prints FAIL
#            or the native reader aborts)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dtype_arr_mod.f90 gap_dtype_arr_sub.f90 gap_dtype_arr_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_dtype_array_stride")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_dtype_array_stride_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_dtype_array_stride_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_dtype_array_stride_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_derived_dtype_array_stride ${FORT_SRCS})

# ── 3) C++ executable (module + main native, SET_ARR converted) ──
#    Only gap_dtype_arr_sub.f90 is linked as C++ — the mixed-build shape
#    that makes its ARR(I_SUB) indexing touch the gfortran-owned descriptor.
set(GENERATED_CPP "${GEN_DIR}/gap_dtype_arr_sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_dtype_array_stride_cpp
    ${GENERATED_CPP} gap_dtype_arr_mod.f90 gap_dtype_arr_main.f90)
set_target_properties(f2c_gap_derived_dtype_array_stride_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_dtype_array_stride_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_dtype_array_stride_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_dtype_array_stride_cpp
    f2c_gap_derived_dtype_array_stride_convert)
add_dependencies(all_cpp f2c_gap_derived_dtype_array_stride_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_dtype_array_stride"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_dtype_array_stride" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_dtype_array_stride" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
