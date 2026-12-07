# gap_array_zerobound_cross_mod_param — module explicit-shape array with a
# 0 lower bound whose upper bound is a cross-file kind-parameterized
# PARAMETER (INTEGER(LONG), PARAMETER :: N = 16, LONG from a third module).
# alforce folds the upper bound to 0 and emits a 1-element array:
#   f2c_i4 F2C_ABI_MODULE(gapdim, cceldt)[(0)-(0)+1];   (should be 16)
# The main program writes CCELDT(0:15) and then checks GUARD(0:15) (a
# -1-filled sentinel) is untouched; in C++ the out-of-bounds writes/reads
# corrupt GUARD → DIFF.
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (prints FAIL — guard corrupted)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS kind_mod.f90 const_mod.f90 user_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_array_zerobound_cross_mod_param")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_array_zerobound_cross_mod_param_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_array_zerobound_cross_mod_param_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_array_zerobound_cross_mod_param_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ────────
alforce_add_convert(gap_array_zerobound_cross_mod_param kind_mod.f90 const_mod.f90 user_mod.f90)

# ── 3) C++ executable (all three converted) ─────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/kind_mod.cpp"
    "${GEN_DIR}/const_mod.cpp"
    "${GEN_DIR}/user_mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_array_zerobound_cross_mod_param_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_array_zerobound_cross_mod_param_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_array_zerobound_cross_mod_param_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_array_zerobound_cross_mod_param_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_array_zerobound_cross_mod_param_cpp f2c_gap_array_zerobound_cross_mod_param_convert)
add_dependencies(all_cpp f2c_gap_array_zerobound_cross_mod_param_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_array_zerobound_cross_mod_param"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_array_zerobound_cross_mod_param" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_array_zerobound_cross_mod_param" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
