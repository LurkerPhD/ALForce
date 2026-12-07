# gap_module_var_symbol_missing — a pure-data MODULE converted to C++ drops the
# definitions of its module variables, so any unit referencing them fails to
# link with `undefined reference to __m2_MOD_slu_info / __m2_MOD_slu_factors`.
#
# Unlike gap_use_only_internal_module_var (where the module stays native
# Fortran and the bug is the *unmangled* bare reference), here the MODULE stem
# itself IS converted to C++ (mirroring the SuperLU_STUF cycle), and the bug is
# that lowering emits an empty translation unit — the module's global variables
# are appended to file_level_static_vars but that list is merged into global_vars
# only after the `if not extern_blocks and not file_constructors` early return.
#
# alforce:   FAIL (link: undefined reference to __m2_MOD_slu_info / _slu_factors)
# Fortran:   PASS (prints PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_var_symbol_missing")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_var_symbol_missing_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_var_symbol_missing_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_var_symbol_missing_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 AND sub.f90 → C++) ──────────
#    Both files are converted; the module is internal to the converted set.
alforce_add_convert(gap_module_var_symbol_missing mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 native, mod.cpp + sub.cpp C++) ─────
#    mod.f90 is fully replaced by its C++ translation (the current-cycle stem),
#    mirroring SuperLU_STUF.f90 → SuperLU_STUF.cpp.  driver.f90 does NOT `USE m2`
#    (it only calls setvals), so no m2.mod is required for the mixed link.
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_var_symbol_missing_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_var_symbol_missing_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_var_symbol_missing_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_var_symbol_missing_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_var_symbol_missing_cpp f2c_gap_module_var_symbol_missing_convert)
add_dependencies(all_cpp f2c_gap_module_var_symbol_missing_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_var_symbol_missing"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_var_symbol_missing" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_var_symbol_missing" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
