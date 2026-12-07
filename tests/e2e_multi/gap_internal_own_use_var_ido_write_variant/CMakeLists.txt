# gap_internal_own_use_var_ido_write_variant — discriminating variant: the
# CONTAINS child has its OWN `USE ... ONLY:` module arrays (t1m/t1t) inside a
# WRITE implied-DO AND simultaneously reads the HOST's own USE import (marker)
# via host association in the same WRITE list.
#
# Discriminates the authoritative fix (bind the child's own-USE imports to
# local aliases in the child lambda scope, like the top-level unit path) from
# the half-proxy fix (call _bind_module_aliases on the child BUT keep its
# parent-import merge): the merge binds `auto &marker = F2C_ABI_MODULE(...)`
# inside the child, then the host's own bind_module_aliases walk descends into
# the child lambda and rewrites that alias declaration's initializer to the
# host alias → `auto marker = marker;` (self-initialization, reads an
# uninitialized object) → garbage in the marker column → DIFF.  The
# authoritative fix binds child own-USE imports only; the child's
# host-association reference is rewritten by the host's own recursive alias
# walk to the host-scope alias (captured by the child's `[&]` lambda) and
# prints the correct value.
#
# sub.f90 is converted to C++; mod.f90 and driver.f90 stay native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_internal_own_use_var_ido_write_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_internal_own_use_var_ido_write_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_internal_own_use_var_ido_write_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_internal_own_use_var_ido_write_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_internal_own_use_var_ido_write_variant sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_internal_own_use_var_ido_write_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_internal_own_use_var_ido_write_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_internal_own_use_var_ido_write_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_internal_own_use_var_ido_write_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_internal_own_use_var_ido_write_variant_cpp f2c_gap_internal_own_use_var_ido_write_variant_convert)
add_dependencies(all_cpp f2c_gap_internal_own_use_var_ido_write_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_internal_own_use_var_ido_write_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_internal_own_use_var_ido_write_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_internal_own_use_var_ido_write_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
