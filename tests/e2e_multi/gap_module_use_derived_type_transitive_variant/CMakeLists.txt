# gap_module_use_derived_type_transitive_variant — discriminating variant:
# ALL modules (types_mod, desc_mod, cc_elfo) are converted to C++, leaving
# only the native driver.f90 to `USE desc_mod` at runtime.
#
# The transitive stub chain must therefore be complete: the pipeline's
# stub compilation must emit types_mod.mod (with the `output_targets` TYPE
# definition, see gap_module_use_derived_type_transitive) AND then
# desc_mod.mod (which `USE types_mod`) — in dependency order.  A fix that
# only carries the derived type into types_mod's stub but leaves the stub
# compile order wrong would still fail here: desc_mod's stub is compiled
# before types_mod's .mod exists, desc_mod.mod is never emitted, and the
# native driver cannot resolve FORC_OUT ("Cannot open module file
# 'desc_mod.mod'").
#
# deepf2c:   PASS (stub chain: types_mod.mod → desc_mod.mod, driver links)
# Fortran:   PASS (prints F then T)
include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 types.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_use_derived_type_transitive_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_use_derived_type_transitive_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three modules → C++) ──
deepf2c_add_convert(gap_module_use_derived_type_transitive_variant types.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, types/mod/sub.cpp C++) ─
# types.f90 and mod.f90 are NOT compiled natively here, so the only
# desc_mod.mod / types_mod.mod on the include path is the pipeline's stub
# compilation output in GEN_DIR — the transitive stub chain must hold.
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
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_use_derived_type_transitive_variant_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_use_derived_type_transitive_variant_cpp f2c_gap_module_use_derived_type_transitive_variant_convert)
add_dependencies(all_cpp f2c_gap_module_use_derived_type_transitive_variant_cpp)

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
