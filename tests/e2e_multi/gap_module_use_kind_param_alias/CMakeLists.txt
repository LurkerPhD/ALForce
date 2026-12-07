# gap_module_use_kind_param_alias — a converted module (mod.f90) defines a
# kind parameter LONG=8 and a mutable module variable counter; the converted
# subroutine sub.f90 USE-imports both.  alforce re-declared the C++-keyword
# kind parameter LONG as a dangling unit-local `f2c_integer long_ = {0};`
# (safe_name_decls did not skip USE imports) and never resolved
# INTEGER(LONG) to 8 bytes; the KIND-suffixed literal 2_8 was also mis-lexed
# as 28 (int("2_8") parses '_' as a Python digit separator), so 2_8**40
# overflowed and the C++ printed garbage.  The module variable must be bound
# once as `auto &counter = F2C_ABI_MODULE(gap_kk_mod, counter);`.
#
# alforce:   FAIL (DIFF — 2_8**40 overflows a 4-byte i, prints garbage)
# Fortran:   PASS (prints 1099511627776 1 / 1099511627776 2)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_use_kind_param_alias")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_use_kind_param_alias_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_use_kind_param_alias_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_use_kind_param_alias_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
#    mod.f90 is passed to the pipeline so ModuleUsePass can resolve
#    gap_kk_mod's exports (the trigger), exactly like PENTIUM_II_KIND.f90
#    is on the MYSTRAN pipeline input while its stem stays native.
alforce_add_convert(gap_module_use_kind_param_alias mod.f90 sub.f90)

# ── 3) C++ executable (driver + mod native, sub.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_use_kind_param_alias_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_use_kind_param_alias_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_use_kind_param_alias_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_use_kind_param_alias_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_use_kind_param_alias_cpp f2c_gap_module_use_kind_param_alias_convert)
add_dependencies(all_cpp f2c_gap_module_use_kind_param_alias_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_use_kind_param_alias"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_use_kind_param_alias" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_use_kind_param_alias" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
