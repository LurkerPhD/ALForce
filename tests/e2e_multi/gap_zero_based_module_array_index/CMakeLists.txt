# gap_zero_based_module_array_index — cross-file access to a zero-based
# module array (IBIT(0:15), as in MYSTRAN's SCONTR.f03) from a converted
# subroutine.
#
# mod.f90 (module with the 0-based array) and sub.f90 (using unit) are both
# converted by the pipeline, so ModuleUsePass resolves IBIT_MOD internally.
# In the mixed build mod.f90 stays native Fortran (mirroring SCONTR.f03,
# whose stem stays .f90), so sub.cpp references `extern f2c_integer
# F2C_ABI_MODULE(ibit_mod, ibit)[]` and lowers IBIT(6) to `ibit[(6 - 1)]`
# (1-based folding), reading ibit[5]=32 instead of IBIT(6)=64.
#   → IAND(64, IBIT(6)) = 0, prints ZERO instead of POSITIVE.
#
# alforce:   FAIL (DIFF: R=0 / ZERO vs R=64 / POSITIVE)
# Fortran:   PASS (prints R= 64 / POSITIVE)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_zero_based_module_array_index")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_zero_based_module_array_index_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_zero_based_module_array_index_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_zero_based_module_array_index_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
#    Both files are passed to the pipeline, so the module is internal.
alforce_add_convert(gap_zero_based_module_array_index mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
#    mod.f90 is compiled natively in the mixed build even though it is in
#    the convert list, mirroring the production mixed build (SCONTR.f03
#    stays .f03 — only its .h is consumed by C++).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_zero_based_module_array_index_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_zero_based_module_array_index_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_zero_based_module_array_index_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_zero_based_module_array_index_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_zero_based_module_array_index_cpp f2c_gap_zero_based_module_array_index_convert)
add_dependencies(all_cpp f2c_gap_zero_based_module_array_index_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_zero_based_module_array_index"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_zero_based_module_array_index" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_zero_based_module_array_index" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
