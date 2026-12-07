# gap_module_1d_slice_lhs_col_rhs — USE-imported external-module 1D array as
# the LHS of a full-slice assignment whose RHS is a 2D local-array column
# section.  alforce lowers STRESS(:) = STRESS_OUT(:,M) to a per-element loop
# on the module-array reference whose RHS stays a whole slice view
# (`stress[_f2c_wi] = stress_out.slice(f2c::range{1, 9}, m)`), and the bare
# C-array module reference cannot take a whole-array copy → g++ type error
# "cannot convert 'f2c::arr<double, 1>' to 'double'", mirroring
# OFP3_ELFE_2D.cpp:209's compile error (sub.f90 converted; mod.f90 +
# driver.f90 stay native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_1d_slice_lhs_col_rhs")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_1d_slice_lhs_col_rhs_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_1d_slice_lhs_col_rhs_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_1d_slice_lhs_col_rhs_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution only,
#        sub.f90 → C++) ───────────────────────────────────────
# mod.f90 is in the convert list ONLY so the symbol collector sees STRESS's
# explicit-shape declaration (mirroring MODEL_STUF.f90 feeding the collector
# while staying a native stem in the MYSTRAN mixed build).
alforce_add_convert(gap_module_1d_slice_lhs_col_rhs mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_1d_slice_lhs_col_rhs_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_1d_slice_lhs_col_rhs_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_1d_slice_lhs_col_rhs_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_1d_slice_lhs_col_rhs_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_1d_slice_lhs_col_rhs_cpp f2c_gap_module_1d_slice_lhs_col_rhs_convert)
add_dependencies(all_cpp f2c_gap_module_1d_slice_lhs_col_rhs_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_1d_slice_lhs_col_rhs"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_1d_slice_lhs_col_rhs" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_1d_slice_lhs_col_rhs" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
