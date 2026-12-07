# gap_char_dummy_shadow_module_array_variant — a CONTAINS-internal LOCAL
# VARIABLE (not a dummy) shadows a USE-imported external-module ALLOCATABLE
# CHARACTER array, consumed by an expression reference AND a forwarded CALL.
#
# host.f90 is converted to C++; mod.f90 (module + callee) and driver.f90
# stay native Fortran.  Proxy fixes fail:
#   - dummy-only shadow checks: the shadowing entity is a local variable →
#     descriptor misclassification persists (title.base() BUILD_FAIL);
#   - call-path-only fixes: the expression path still mangles the name to
#     the module descriptor → out = title type mismatch / DIFF.
#
# alforce:   FAIL under proxy fixes
# alforce:   PASS under the root fix (prints CALLEE: LOCAL TITLE / LOCAL TITLE)
# Fortran:   PASS (prints CALLEE: LOCAL TITLE / LOCAL TITLE)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 host.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_dummy_shadow_module_array_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_dummy_shadow_module_array_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_dummy_shadow_module_array_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_dummy_shadow_module_array_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only host.f90 → C++) ──────────
alforce_add_convert(gap_char_dummy_shadow_module_array_variant host.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, host.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/host.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_dummy_shadow_module_array_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_char_dummy_shadow_module_array_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_dummy_shadow_module_array_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_dummy_shadow_module_array_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_dummy_shadow_module_array_variant_cpp f2c_gap_char_dummy_shadow_module_array_variant_convert)
add_dependencies(all_cpp f2c_gap_char_dummy_shadow_module_array_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_dummy_shadow_module_array_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_dummy_shadow_module_array_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_dummy_shadow_module_array_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
