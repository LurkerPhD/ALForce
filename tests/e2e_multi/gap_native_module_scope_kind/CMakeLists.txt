# gap_native_module_scope_kind — a MODULE-SCOPE kind selector that is a symbol
# USE-imported from another native module (D1 in docs/phase1_module_survey.md).
#
# sub_check.f90 is converted to C++; mod_kinds.f90 and mod_b.f90 (the modules)
# and driver.f90 stay native Fortran — the MYSTRAN SCONTR.f03 /
# CC_OUTPUT_DESCRIBERS.f90 mixed-build split.
#
# Path B (ModuleUsePass._scan_module_file) hand-derives a native module's
# declarations from the raw AST, and its kind handling (_ast_struct_kinds)
# covers DERIVED-TYPE MEMBERS ONLY.  A module-scope `REAL(dp) :: x` is
# therefore mapped at the default REAL width instead of the selected kind.
# The converted unit then sees the wrong width for it.
#
# Fortran:   PASS (kind(x) = 8, storage_size(x) = 64)
# alforce:   FAIL (kind(x) = 4, storage_size(x) = 32) — the default width
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_check.f90 mod_kinds.f90 mod_b.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_native_module_scope_kind")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_native_module_scope_kind_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_native_module_scope_kind_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_native_module_scope_kind_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub_check.f90 → C++) ──────
alforce_add_convert(gap_native_module_scope_kind sub_check.f90)

# ── 3) C++ executable (driver + mod_kinds/mod_b native, sub_check.cpp C++) ─
# mod_kinds.f90 / mod_b.f90 are compiled into both targets → each writes its
# own .mod, so the module directories MUST differ or ninja reports "multiple
# rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub_check.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_native_module_scope_kind_cpp
    driver.f90 ${GENERATED_CPP} mod_kinds.f90 mod_b.f90)
set_target_properties(f2c_gap_native_module_scope_kind_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_native_module_scope_kind_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_native_module_scope_kind_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_native_module_scope_kind_cpp f2c_gap_native_module_scope_kind_convert)
add_dependencies(all_cpp f2c_gap_native_module_scope_kind_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_native_module_scope_kind"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_native_module_scope_kind" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_native_module_scope_kind" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
