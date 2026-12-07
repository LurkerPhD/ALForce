# gap_module_explicit_shape_arr_decl_conflict — module explicit-shape array
# declared with two different C++ types in the same translation unit.
#
# Extracted from benchmarks/MYSTRAN/Source/LK1/LINK1/LINK0.f90 (BUILD_FAIL,
# bisect_logs/068.log).  LINK0.cpp includes both L1A/LOADC.h (which includes
# Modules/MODEL_STUF.h) and EMG1/EMG.h:
#   - MODEL_STUF.h  (converted module definition) declares
#     `extern f2c::arr<f2c_i4> F2C_ABI_MODULE(model_stuf, isolid);`
#   - EMG.h         (USE site, module treated as external) declares
#     `extern f2c_i4 F2C_ABI_MODULE(model_stuf, isolid)[6];`
#   → `error: conflicting declaration 'f2c_i4 __model_stuf_MOD_isolid [6]'`
#     / `previous declaration as 'f2c::arr<int, 1> __model_stuf_MOD_isolid'`
#   (same for te: `f2c::arr<f2c_r8, 2>` vs `f2c_r8 [3 * 3]`).
#
# Root cause: the using unit's header (sub.h / EMG.h) must #include the
# converted module header (mod.h / MODEL_STUF.h) because the extern
# declaration of the USE-imported derived-type variable (t1 ep) needs the
# struct definition.  That same module header also declares the module's own
# explicit-shape arrays as `f2c::arr` (definition-side view), while the using
# header redundantly re-declares the USE-imported explicit-shape arrays as
# bare C arrays (external-module flat-storage view) — two different C++
# types for one linker symbol in one TU.
#
# (gap_module_arr_decl_conflict covers the ALLOCATABLE / deferred-shape
# variant: `f2c::arr` vs `f2c::fortran_array` descriptor view.)
#
# alforce:   FAIL (build: conflicting declaration 'f2c_integer
#            __mod_MOD_isolid [6]' vs 'f2c::arr<int, 1> __mod_MOD_isolid')
# Fortran:   PASS (prints PASS: isolid= 42 te= 3.5 ep= 7 8)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_explicit_shape_arr_decl_conflict")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_explicit_shape_arr_decl_conflict_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_explicit_shape_arr_decl_conflict_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_explicit_shape_arr_decl_conflict_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ──
alforce_add_convert(gap_module_explicit_shape_arr_decl_conflict mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ──
#    mod.f90 is compiled natively in the mixed build even though it is in the
#    convert list, mirroring the production mixed build (MODEL_STUF.f03 stays
#    .f03).  sub.cpp fails to COMPILE (conflicting declarations in sub.h).
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_explicit_shape_arr_decl_conflict_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_explicit_shape_arr_decl_conflict_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_explicit_shape_arr_decl_conflict_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_explicit_shape_arr_decl_conflict_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_explicit_shape_arr_decl_conflict_cpp f2c_gap_module_explicit_shape_arr_decl_conflict_convert)
add_dependencies(all_cpp f2c_gap_module_explicit_shape_arr_decl_conflict_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_explicit_shape_arr_decl_conflict"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_explicit_shape_arr_decl_conflict" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_explicit_shape_arr_decl_conflict" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
