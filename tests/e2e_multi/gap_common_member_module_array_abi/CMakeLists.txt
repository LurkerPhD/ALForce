# gap_common_member_module_array_abi — a global COMMON member whose name
# collides with a module ALLOCATABLE array variable.
#
# MYSTRAN root cause (EMG2/ELMTLB.f90 CRASHED, 300/470 decks): BANDIT's
# `COMMON /ELEM/ ... ME(160)` registers a global COMMON member `me` before the
# `MODEL_STUF` module variable `me` is consulted, so ModuleUsePass skips
# installing the module array into the using unit's scope (the
# gap_common_var_pollutes_module_array guard: `gsym.is_common → continue`).
# The using unit's `gs.get("me")` then resolves to nothing (the COMMON member
# is excluded from per-unit lookup), CallABIClassifier misclassifies the
# actual argument as `scalar` instead of `array`, and lowering emits
# `matget(&me, ...)` — the FORTRAN_ARRAY DESCRIPTOR address — where the
# callee (a native-pointer explicit-shape dummy) expects the raw data
# pointer.  matget/matput then read/write the descriptor memory; the `data`
# field is overwritten with garbage and the follow-up `me(i,j)` access
# SIGSEGVs.  Control: `ke` (no COMMON collision) lowers to `ke.base()` and
# stays correct.
#
# Converted files: bandit.f90 (COMMON member), model.f90 (module array),
# matget.f90 / matput.f90 (callees), elmtlb.f90 (using unit).  driver.f90 and
# the modules stay native Fortran in the C++ executable, mirroring the
# MYSTRAN mixed build.
#
# alforce:   FAIL (C++ exe SIGSEGV — descriptor corrupted)
# Fortran:   PASS (prints me(1,1)= 3.0 ke(1,1)= 3.0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 bandit.f90 model.f90 matget.f90 matput.f90 elmtlb.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_common_member_module_array_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_common_member_module_array_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_common_member_module_array_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_common_member_module_array_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — all five files → C++) ────────
#    bandit.f90 / model.f90 / matget.f90 / matput.f90 / elmtlb.f90 are all
#    passed to the pipeline (see f2c_convert.txt), so SymbolCollector sees the
#    global COMMON member `me` AND the module array `me`.
alforce_add_convert(gap_common_member_module_array_abi
    bandit.f90 model.f90 matget.f90 matput.f90 elmtlb.f90)

# ── 3) C++ executable (driver + modules native, callee/using-unit C++) ──
#    driver.f90, bandit.f90 (COMMON storage) and model.f90 (module arrays)
#    stay native Fortran, mirroring the production mixed build (BANDIT /
#    MODEL_STUF stay .f90 in MYSTRAN).
set(GENERATED_CPP
    "${GEN_DIR}/elmtlb.cpp" "${GEN_DIR}/matget.cpp" "${GEN_DIR}/matput.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_common_member_module_array_abi_cpp
    driver.f90 bandit.f90 model.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_common_member_module_array_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_common_member_module_array_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_common_member_module_array_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_common_member_module_array_abi_cpp f2c_gap_common_member_module_array_abi_convert)
add_dependencies(all_cpp f2c_gap_common_member_module_array_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_common_member_module_array_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_common_member_module_array_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_common_member_module_array_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
