# gap_module_alloc_array_assign_fill_variant — discriminating variant of
# gap_module_alloc_array_assign_fill: the descriptor whole-array assignment
# with a SLICE RHS (KLL(:) = LOCAL_VEC(1:N)).  An arr-only fill() overload
# (template <int R> void fill(const arr<T, R>&)) would pass the base case —
# whose RHS is a whole local arr — but fail here, where the RHS lowers to
# local_vec.slice({1, n}) (an f2c::arr slice_proxy, not an arr).  The fix
# must accept any runtime array operand (_is_arr_operand), so this variant
# pins the discriminating shape.
#
# sub.f90 is converted to C++; mod.f90 (defines the ALLOCATABLE arrays) and
# main.f90 stay native Fortran — the mixed-build shape that makes KLL a
# native-Fortran module descriptor (`F2C_ABI_MODULE(gap_kll_mod, kll)`),
# where stmt_hir._lower_module_array_whole_assign lowers the whole-array
# assignment to `.fill(val)`.
#
# alforce:   PASS (with the _is_arr_operand fill overload)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 sub.f90 gap_kll_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_alloc_array_assign_fill_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_alloc_array_assign_fill_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_alloc_array_assign_fill_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_alloc_array_assign_fill_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files, so ModuleUsePass can
#       resolve the module-array types; only sub.f90 is linked as C++) ──
alforce_add_convert(gap_module_alloc_array_assign_fill_variant ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_alloc_array_assign_fill_variant_cpp
    main.f90 ${GENERATED_CPP} gap_kll_mod.f90)
set_target_properties(f2c_gap_module_alloc_array_assign_fill_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_alloc_array_assign_fill_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_alloc_array_assign_fill_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_alloc_array_assign_fill_variant_cpp f2c_gap_module_alloc_array_assign_fill_variant_convert)
add_dependencies(all_cpp f2c_gap_module_alloc_array_assign_fill_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_alloc_array_assign_fill_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_alloc_array_assign_fill_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_alloc_array_assign_fill_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
