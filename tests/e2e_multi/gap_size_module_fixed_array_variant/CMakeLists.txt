# gap_size_module_fixed_array_variant — discriminating variant of
# gap_size_module_fixed_array: SIZE() inquiry (with explicit DIM) on a
# USE-imported cross-file module NON-SQUARE FIXED-SIZE array, plus a
# flat-view subscript access.
#
# Same mixed-build shape as the parent gap: sub.f90 is converted to C++;
# mod.f90 (defining ARR(2,5)) is listed in f2c_convert.txt so the
# pipeline collects ARR as an array global and resolves its type, but is
# compiled natively in the mixed build.  The generated header declares
#   extern f2c_r8 F2C_ABI_MODULE(gap_size_variant_mod, arr)[2 * 5];
# (a plain C array — the Fortran ABI flat view).  The non-square shape
# + subscript access discriminate the proxy fixes: a flat size overload
# cannot answer SIZE(ARR,1)=2 / SIZE(ARR,2)=5, and a multidimensional
# re-declaration breaks the flat column-major subscript.
#
# alforce:   PASS (after the SIZE fold fix; prints PASS)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_size_module_fixed_array_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_size_module_fixed_array_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_size_module_fixed_array_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_size_module_fixed_array_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution + sub.f90) ──
alforce_add_convert(gap_size_module_fixed_array_variant mod.f90 sub.f90)

# ── 3) C++ executable (driver + mod native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_size_module_fixed_array_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_size_module_fixed_array_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_size_module_fixed_array_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_size_module_fixed_array_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_size_module_fixed_array_variant_cpp f2c_gap_size_module_fixed_array_variant_convert)
add_dependencies(all_cpp f2c_gap_size_module_fixed_array_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_size_module_fixed_array_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_size_module_fixed_array_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_size_module_fixed_array_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
