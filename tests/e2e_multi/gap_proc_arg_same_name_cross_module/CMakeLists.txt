# gap_proc_arg_same_name_cross_module — a module procedure passed as a
# procedure ACTUAL is resolved through a name->module map that is GLOBAL and
# keyed by name alone, ignoring the calling unit's own module.
#
# user_mod.run_user and other_mod.run_other each pass their OWN module's
# `callback` to sink().  src/lowering/expr_hir.py:module_proc_owner() answers
# with ctx.module_proc_map[name], which holds exactly one owner for the whole
# program, so BOTH converted TUs reference the same module's callback:
#   other_mod.cpp:  F2C_ABI_MODULE(user_mod, sink)(&F2C_ABI_MODULE(user_mod, callback))
#   (it defines F2C_ABI_MODULE(other_mod, callback) two lines below)
# The program therefore runs user_mod's callback twice -> wrong output.
#
# Which module wins the map is not stable (it is the last writer), so the
# case is written SYMMETRICALLY: both modules pass their own callback, and
# one of the two TUs must be wrong regardless of the winner.
#
# Fortran:   PASS (prints one line per module, then PASS)
# alforce:   DIFF  (both lines come from the same module)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS user_mod.f90 other_mod.f90 driver.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_proc_arg_same_name_cross_module")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_proc_arg_same_name_cross_module_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_proc_arg_same_name_cross_module_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_proc_arg_same_name_cross_module_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ────────
alforce_add_convert(gap_proc_arg_same_name_cross_module user_mod.f90 other_mod.f90 driver.f90)

# ── 3) C++ executable (all three converted) ─────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/user_mod.cpp"
    "${GEN_DIR}/other_mod.cpp"
    "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_proc_arg_same_name_cross_module_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_proc_arg_same_name_cross_module_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_proc_arg_same_name_cross_module_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_proc_arg_same_name_cross_module_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_proc_arg_same_name_cross_module_cpp f2c_gap_proc_arg_same_name_cross_module_convert)
add_dependencies(all_cpp f2c_gap_proc_arg_same_name_cross_module_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_proc_arg_same_name_cross_module"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_proc_arg_same_name_cross_module" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_proc_arg_same_name_cross_module" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
