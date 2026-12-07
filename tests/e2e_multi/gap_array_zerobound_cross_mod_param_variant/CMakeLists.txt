# gap_array_zerobound_cross_mod_param_variant — discriminating variant.
# Module explicit-shape arrays whose upper bound is a cross-file
# kind-parameterized PARAMETER expression, in DIFFERENT placeholder shapes
# than the parent test: AA(1:N) (lower=1 → ast_to_hir placeholder extent
# "0") and BB(2:N+1) (lower=2 → placeholder "(0)-(2)+1").  A fix that
# special-cases the parent test's "(0)-(0)+1" placeholder string silently
# passes the parent but fails here; the authoritative fix (DeclResolutionPass
# recomputes extents from the HIR dim expressions and refreshes the
# ModuleUsePass module_vars snapshot) handles every placeholder shape.
# The implied-DO initializers (/7, I=1, N)/ and (/3, I=2, N+1)/ also fold
# their cross-module PARAMETER bounds (guard sentinel values detect a
# missing/zero init).
#
# Fortran:   PASS (prints PASS)
# alforce:   PASS after fix (16-element AA/BB with correct values)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS kind_mod.f90 const_mod.f90 user_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_array_zerobound_cross_mod_param_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_array_zerobound_cross_mod_param_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_array_zerobound_cross_mod_param_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_array_zerobound_cross_mod_param_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ────────
alforce_add_convert(gap_array_zerobound_cross_mod_param_variant kind_mod.f90 const_mod.f90 user_mod.f90)

# ── 3) C++ executable (all three converted) ─────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/kind_mod.cpp"
    "${GEN_DIR}/const_mod.cpp"
    "${GEN_DIR}/user_mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_array_zerobound_cross_mod_param_variant_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_array_zerobound_cross_mod_param_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_array_zerobound_cross_mod_param_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_array_zerobound_cross_mod_param_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_array_zerobound_cross_mod_param_variant_cpp f2c_gap_array_zerobound_cross_mod_param_variant_convert)
add_dependencies(all_cpp f2c_gap_array_zerobound_cross_mod_param_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_array_zerobound_cross_mod_param_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_array_zerobound_cross_mod_param_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_array_zerobound_cross_mod_param_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
