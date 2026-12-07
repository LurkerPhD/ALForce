# gap_derived_dtype_array_stride_variant — discriminating variant of the
# derived-type array stride gap.
#
# Base test (gap_derived_dtype_array_stride) exercises only 1-D
# ``ARR(I_SUB)%SID``; a proxy fix special-casing the single-index
# ``fortran_array::operator()(int)`` would pass it while the variadic
# ``operator()(I...)`` (rank >= 2) still indexes with sizeof(T).  This
# variant drives the same clobber scenario through a RANK-2 array
# (``ARR2(I,J)%SID``), so it passes only when the variadic index path
# uses the descriptor's recorded span (gfortran 440 vs C++ sizeof 296).
#
# Fortran:   PASS (prints PASS)
# alforce:   PASS only with the span-correct variadic index path.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dtype_arr_var_mod.f90 gap_dtype_arr_var_sub.f90 gap_dtype_arr_var_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_dtype_array_stride_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_dtype_array_stride_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_dtype_array_stride_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_dtype_array_stride_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_derived_dtype_array_stride_variant ${FORT_SRCS})

# ── 3) C++ executable (module + main native, SET_ARR2 converted) ──
set(GENERATED_CPP "${GEN_DIR}/gap_dtype_arr_var_sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_dtype_array_stride_variant_cpp
    ${GENERATED_CPP} gap_dtype_arr_var_mod.f90 gap_dtype_arr_var_main.f90)
set_target_properties(f2c_gap_derived_dtype_array_stride_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_dtype_array_stride_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_dtype_array_stride_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_dtype_array_stride_variant_cpp
    f2c_gap_derived_dtype_array_stride_variant_convert)
add_dependencies(all_cpp f2c_gap_derived_dtype_array_stride_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_dtype_array_stride_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_dtype_array_stride_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_dtype_array_stride_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
