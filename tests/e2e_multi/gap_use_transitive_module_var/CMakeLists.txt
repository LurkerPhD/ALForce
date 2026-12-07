# gap_use_transitive_module_var — USE ... ONLY of a variable re-exported
# transitively through an intermediate module.
#
#   b_mod.f90  defines `x = 7`            (leaf, native Fortran)
#   a_mod.f90  `use b_mod, only: x`       (intermediate, native Fortran)
#   sub.f90    `use a_mod, only: x`; write x   (converted to C++)
#   driver.f90 calls bump()               (native Fortran)
#
# Fortran use-association is transitive: `x` is public in b_mod, so after
# a_mod does `use b_mod, only: x`, `x` is visible through `use a_mod`.  The
# Fortran reference prints 7.
#
# alforce only re-parses a module's OWN declarations to resolve an imported
# variable's type (ModuleUsePass._collect_external_module_vars ->
# _scan_module_vars_in_file collects _ASTDeclaration entries).  a_mod declares
# nothing — it only USEs b_mod — so `x` is unresolvable and sub.cpp references
# `x` as a bare identifier with no extern declaration → BUILD_FAIL.
#
# alforce:   FAIL (build: 'x' was not declared in this scope)
# Fortran:   PASS (prints 7)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 b_mod.f90 a_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_transitive_module_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_use_transitive_module_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_transitive_module_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_use_transitive_module_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_use_transitive_module_var sub.f90)

# ── 3) C++ executable (driver + b_mod + a_mod native, sub.cpp C++) ─
# b_mod.f90/a_mod.f90 are compiled into both targets → each writes its own
# .mod, so the module directories MUST differ or ninja reports "multiple
# rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_use_transitive_module_var_cpp
    driver.f90 ${GENERATED_CPP} b_mod.f90 a_mod.f90)
set_target_properties(f2c_gap_use_transitive_module_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_transitive_module_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_transitive_module_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_use_transitive_module_var_cpp f2c_gap_use_transitive_module_var_convert)
add_dependencies(all_cpp f2c_gap_use_transitive_module_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_transitive_module_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_transitive_module_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_transitive_module_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
