# gap_module_array_explicit_shape — module ALLOCATABLE array passed to an
# explicit-shape dummy, after an array-element reference to the same array.
#
# Extracted from benchmarks/MYSTRAN/Source/LK4/EIG_LANCZOS_ARPACK_ADAPTIVE.f90
# (edd cycle FAIL: CRASHED on EB-GUYAN-03-LANCZOS).
#
# mod.f90 defines the ALLOCATABLE arrays (kept native Fortran).  fill.f90 has
# explicit-shape dummies (expects raw data pointers).  main.f90 USEs the
# module, READS an array element (I_A(1) — this array-element reference makes
# the symbol collector mint an is_array=False unit-scope symbol for I_A,
# shadowing the module array symbol), then passes the whole arrays to FILL_MAT.
#
# The call ABI classifier then classifies I_A/J_A/A as scalar (not array),
# so lowering emits &i_a (the native-Fortran descriptor's address) instead of
# i_a.base() (the data pointer).  FILL_MAT writes through the descriptor as if
# it were a data buffer → the descriptor's first 8 bytes (data pointer + part
# of offset) are clobbered by the two INTEGER(4) row-pointer values → the next
# read of I_A(I) dereferences a garbage pointer → SIGSEGV.
#
# alforce:   FAIL (CRASHED at runtime — descriptor clobbered)
# Fortran:   PASS (prints GAP_SELFCHECK_PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS MOD_SPARSE_M.f90 FILL_MAT.f90 GAP_MODULE_ARRAY_EXP.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_array_explicit_shape")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_array_explicit_shape_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_array_explicit_shape_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_array_explicit_shape_${FC_COMPILER})

# ── 2) Convert target (pipeline — PROGRAM + defining module → C++) ──
# MOD_SPARSE_M is in the convert list ONLY for type resolution (the mixed
# build compiles it natively, mirroring SPARSE_MATRICES.f90 staying native
# while EIG_LANCZOS_ARPACK_ADAPTIVE.f90 is converted).
alforce_add_convert(gap_module_array_explicit_shape
    MOD_SPARSE_M.f90 GAP_MODULE_ARRAY_EXP.f90)

# ── 3) C++ executable (MOD_SPARSE_M.f90 + FILL_MAT.f90 native, PROGRAM cpp) ─
set(GENERATED_CPP "${GEN_DIR}/GAP_MODULE_ARRAY_EXP.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_array_explicit_shape_cpp
    MOD_SPARSE_M.f90 FILL_MAT.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_array_explicit_shape_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_array_explicit_shape_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_array_explicit_shape_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_array_explicit_shape_cpp f2c_gap_module_array_explicit_shape_convert)
add_dependencies(all_cpp f2c_gap_module_array_explicit_shape_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_array_explicit_shape"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_array_explicit_shape" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_array_explicit_shape" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
