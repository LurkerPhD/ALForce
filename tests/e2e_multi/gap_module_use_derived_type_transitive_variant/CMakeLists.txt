# gap_module_use_derived_type_transitive_variant — discriminating variant:
# ALL modules (types_mod, desc_mod, cc_elfo) are converted to C++, leaving
# only the native driver.f90 to `USE desc_mod` at runtime.
#
# The pipeline no longer emits .mod files for converted modules (the module
# stub mechanism was removed), so the two .mod files the native driver needs
# (types_mod.mod, then desc_mod.mod which `USE types_mod` — dependency
# order) are emitted here by the mod-only target (section 3.5): it compiles
# types.f90 and mod.f90 with the Fortran compiler but never links their
# object files, because the symbols are provided by mod.cpp via
# F2C_ABI_MODULE.  This keeps the discriminating shape — converted modules
# must make `output_targets` resolvable in mod.cpp/sub.cpp without any
# native module object in the link — while making the .mod supply a pure
# test-infra concern.
#
# alforce:   FAIL (see section 3.5 comment for the exact failure mode)
# Fortran:   PASS (prints F then T)
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 types.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_use_derived_type_transitive_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three modules → C++) ──
alforce_add_convert(gap_module_use_derived_type_transitive_variant types.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, types/mod/sub.cpp C++) ─
# types.f90 and mod.f90 are NOT compiled natively in this target, so the
# only desc_mod.mod / types_mod.mod on the include path is the mod-only
# target's output in "${GEN_DIR}/mod_cpp" (section 3.5) — the transitive
# chain (types_mod.mod → desc_mod.mod) must hold there.  The target's
# Fortran_MODULE_DIRECTORY ("${GEN_DIR}/mod_cpp") doubles as the driver
# compile's module include dir, so CMake orders driver.f90 after the .mod
# outputs via the OBJECT_DEPENDS below.
set(GENERATED_TYPES_CPP "${GEN_DIR}/types.cpp")
set(GENERATED_MOD_CPP "${GEN_DIR}/mod.cpp")
set(GENERATED_SUB_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_TYPES_CPP} ${GENERATED_MOD_CPP} ${GENERATED_SUB_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_use_derived_type_transitive_variant_cpp
    driver.f90 ${GENERATED_TYPES_CPP} ${GENERATED_MOD_CPP} ${GENERATED_SUB_CPP})
set_target_properties(f2c_gap_module_use_derived_type_transitive_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_use_derived_type_transitive_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_use_derived_type_transitive_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_use_derived_type_transitive_variant_cpp f2c_gap_module_use_derived_type_transitive_variant_convert)
add_dependencies(all_cpp f2c_gap_module_use_derived_type_transitive_variant_cpp)

# ── 3.5) Mod-only target: emit .mod for the converted modules ──
#    Compile-only, never linked: the pipeline no longer emits .mod for
#    converted modules (module stub mechanism removed), so the native
#    driver's `use desc_mod` would fail with "Cannot open module file".
#    types.f90 and mod.f90 are compiled here in dependency order (types_mod
#    first — desc_mod USEs types_mod) to the driver's module directory, but
#    the object files are NOT linked — types.cpp/mod.cpp provide the
#    struct/symbols via the converted module definitions (same mangled
#    names the Fortran objects would produce, so linking both would
#    duplicate them).  What remains under test: mod.cpp/sub.cpp must make
#    `output_targets` resolvable (transitive USE of the derived type with
#    no native module object in the link) — the discriminating gap of this
#    variant.
set(MODONLY_OUT
    "${GEN_DIR}/mod_cpp/types_mod.mod"
    "${GEN_DIR}/mod_cpp/desc_mod.mod")
separate_arguments(_F2C_FORT_FLAGS_LIST UNIX_COMMAND "${F2C_FORT_FLAGS}")
add_custom_command(
    OUTPUT ${MODONLY_OUT}
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}/mod_cpp"
    COMMAND ${CMAKE_Fortran_COMPILER} ${_F2C_FORT_FLAGS_LIST}
        ${FORT_MOD_PREFIX} "${GEN_DIR}/mod_cpp"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/types.f90"
        -o "${GEN_DIR}/mod_cpp/types_modonly.o"
    COMMAND ${CMAKE_Fortran_COMPILER} ${_F2C_FORT_FLAGS_LIST}
        ${FORT_MOD_PREFIX} "${GEN_DIR}/mod_cpp"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/mod.f90"
        -o "${GEN_DIR}/mod_cpp/mod_modonly.o"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/types.f90"
            "${CMAKE_CURRENT_SOURCE_DIR}/mod.f90"
    COMMENT "[f2c] gap_module_use_derived_type_transitive_variant mod-only .mod emit")
add_custom_target(f2c_gap_module_use_derived_type_transitive_variant_modonly
    DEPENDS ${MODONLY_OUT})
add_dependencies(f2c_gap_module_use_derived_type_transitive_variant_cpp
    f2c_gap_module_use_derived_type_transitive_variant_modonly)
# Ninja orders the executable's driver.f90.o against the .mod outputs only
# through an explicit file-level edge (the target-level add_dependencies
# above alone does not order sub-edges); OBJECT_DEPENDS pins the driver
# compile to the two .mod files this target emits.
set_property(SOURCE driver.f90 APPEND PROPERTY
    OBJECT_DEPENDS ${MODONLY_OUT})

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_use_derived_type_transitive_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_use_derived_type_transitive_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_use_derived_type_transitive_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
