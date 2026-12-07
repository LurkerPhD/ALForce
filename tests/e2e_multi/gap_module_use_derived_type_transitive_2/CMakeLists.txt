# gap_module_use_derived_type_transitive_2 — a derived-type module variable
# (with a structure-constructor initializer) whose type is defined in a
# TRANSITIVE module (desc_mod USEs types_mod), imported by the converted
# subroutine via `USE desc_mod, ONLY: stre_out`.  Mirrors CC_STRE's STRE_OUT.
#
# types.f90 (defines `output_targets`), mod.f90 (module var `stre_out`) and
# sub.f90 (using unit) are all converted by the pipeline, so ModuleUsePass
# treats the modules as INTERNAL.  In the mixed build the modules stay native
# Fortran (mirroring DERIVED_DATA_TYPES / CC_OUTPUT_DESCRIBERS in MYSTRAN,
# whose stems stay .f90).  sub.h emits `extern output_targets
# F2C_ABI_MODULE(desc_mod, stre_out);` but the `struct output_targets`
# definition lives only in types.h, which sub.h never includes (nor re-emits)
# → BUILD_FAIL, mirroring CC_STRE.h referencing `output_targets`.
#
# alforce:   FAIL (build: 'output_targets' does not name a type)
# Fortran:   PASS (prints F T T)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 types.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_use_derived_type_transitive_2")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_use_derived_type_transitive_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_use_derived_type_transitive_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_use_derived_type_transitive_2_${FC_COMPILER})

# ── 2) Convert target (pipeline — types.f90 + mod.f90 + sub.f90 → C++) ──
#    All three files are passed to the pipeline, so both modules are internal.
alforce_add_convert(gap_module_use_derived_type_transitive_2 types.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 + types.f90 native, sub.cpp C++) ─
#    types.f90 and mod.f90 are compiled natively in the mixed build even
#    though they are in the convert list, mirroring the production mixed build
#    (DERIVED_DATA_TYPES / CC_OUTPUT_DESCRIBERS stay .f90).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_use_derived_type_transitive_2_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 types.f90)
set_target_properties(f2c_gap_module_use_derived_type_transitive_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_use_derived_type_transitive_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_use_derived_type_transitive_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_use_derived_type_transitive_2_cpp f2c_gap_module_use_derived_type_transitive_2_convert)
add_dependencies(all_cpp f2c_gap_module_use_derived_type_transitive_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_use_derived_type_transitive_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_use_derived_type_transitive_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_use_derived_type_transitive_2" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
