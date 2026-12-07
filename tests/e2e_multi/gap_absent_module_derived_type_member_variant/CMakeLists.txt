# gap_absent_module_derived_type_member_variant — the USE'd module declaring
# `cell_t` is not in the conversion set (H008 untyped HirMemberAccess before
# the fix).
#
# Same absent-module shape as gap_absent_module_derived_type_member, but the
# declared type is reached through COMPONENTS and plain module procedures
# instead of type-bound bindings — the axis that separates "the type's
# declaration is missing" (this case) from "the binding's native CLASS ABI is
# unimplemented" (the base case, which gfortran cannot even compile with a
# non-polymorphic passed-object dummy).
#
# Fortran: compiles and runs on all 4 configs (amount = 7, weight = 2.5000,
# dtm PASS).  alforce: the consumer converts and the mixed build links and runs.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS dtm_driver.f90 dtm_use.f90 dtm_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_absent_module_derived_type_member_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_absent_module_derived_type_member_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_absent_module_derived_type_member_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_absent_module_derived_type_member_variant_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists ONLY dtm_use.f90 ──
alforce_add_convert(gap_absent_module_derived_type_member_variant dtm_use.f90 dtm_mod.f90 dtm_driver.f90)

# ── 3) C++ executable: Fortran driver + Fortran module + generated .cpp ──
# dtm_mod.f90 is compiled into BOTH targets, so each needs its own module
# directory or ninja reports "multiple rules generate .../dtm_mod.mod".
set(GENERATED_CPP "${GEN_DIR}/dtm_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_absent_module_derived_type_member_variant_cpp
    dtm_driver.f90 dtm_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_absent_module_derived_type_member_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_absent_module_derived_type_member_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_absent_module_derived_type_member_variant_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_absent_module_derived_type_member_variant_cpp
    f2c_gap_absent_module_derived_type_member_variant_convert)
add_dependencies(all_cpp f2c_gap_absent_module_derived_type_member_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_absent_module_derived_type_member_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_absent_module_derived_type_member_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_absent_module_derived_type_member_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
