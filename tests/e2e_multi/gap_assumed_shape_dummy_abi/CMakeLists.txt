# gap_assumed_shape_dummy_abi — converted caller vs native-Fortran module proc
# with assumed-shape array dummy.
#
# Extracted from benchmarks/MYSTRAN/Source/UTIL/SURFACE_FIT.f90 (current edd-loop
# stem, CRASHED Benchmark/plate_01.DAT): SURFACE_FIT.cpp (converted) calls the
# still-native-Fortran LSQ_MYSTRAN module subroutines INCLUD/REGCF, whose
# dummies XROW/BETA are assumed-shape arrays.  gfortran passes assumed-shape
# arrays to module procedures by CFI descriptor; alforce's generated code
# passes a raw data pointer + extent int instead -> SIGSEGV inside
# __lsq_mystran_MOD_includ (verified via gdb on the real plate_01 run).
#
# Layout mirrors the MYSTRAN build:
#   - lsq_mod.f90  (module, defines LSQ_MIN)  — native Fortran
#   - fit_data.f90 (caller, converted)        — C++ (fit_data.cpp)
#   - driver.f90   (PROGRAM, Fortran entry)   — native Fortran
#
# driver.f90 + fit_data.f90 are converted together so the pipeline recognises
# STARTUP/INCLUD/REGCF as module procedures and emits
#   F2C_ABI_MODULE(lsq_min, includ)(&wt, xrow.data(), xrow.extent(0), ...)
# identical in shape to the real SURFACE_FIT.cpp call.
#
# Fortran:   PASS (all 4 configs; prints GAP_SELFCHECK_PASS)
# alforce:   FAIL (C++ runtime error: SIGSEGV in __lsq_min_MOD_includ)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 fit_data.f90 lsq_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_assumed_shape_dummy_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_assumed_shape_dummy_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_assumed_shape_dummy_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_assumed_shape_dummy_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — fit_data.f90 + lsq_mod.f90) ──
# fit_data.f90 is converted to C++; lsq_mod.f90 is in the convert list only so
# the pipeline resolves the module procedures (same trick as
# gap_char_array_descriptor_abi).  lsq_mod.f90 is compiled natively Fortran in
# the C++ executable below, like LSQ_MYSTRAN in the real mixed build.
alforce_add_convert(gap_assumed_shape_dummy_abi ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + lsq_mod.f90 native Fortran, fit_data.cpp C++) ──
# lsq_mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/fit_data.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_assumed_shape_dummy_abi_cpp
    driver.f90 ${GENERATED_CPP} lsq_mod.f90)
set_target_properties(f2c_gap_assumed_shape_dummy_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_assumed_shape_dummy_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_assumed_shape_dummy_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_assumed_shape_dummy_abi_cpp f2c_gap_assumed_shape_dummy_abi_convert)
add_dependencies(all_cpp f2c_gap_assumed_shape_dummy_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_assumed_shape_dummy_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_assumed_shape_dummy_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_assumed_shape_dummy_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
