# gap_separate_module_proc_use_assoc — a separate module procedure reached by
# USE association.  The interface body lives in the module's spec part (public),
# the body in a submodule.  F2018 15.4.3.2 / C.9.4 make such a procedure
# use-associable "even if it is defined in a submodule".
#
# alforce's module export build (src/passes/association_closure.py
# _collect_local_entity_map) never placed the submodule's module-procedure body
# among the ancestor MODULE's local entities, so `USE m, ONLY: fftfreq`
# reported the name PRIVATE or missing and the batch produced no .cpp.
#
# Fortran: PASS    alforce before fix: BUILD_FAIL (no .cpp).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS separate_proc_mod.f90 separate_proc_sub.f90 driver.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_separate_module_proc_use_assoc")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_separate_module_proc_use_assoc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_separate_module_proc_use_assoc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_separate_module_proc_use_assoc_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ────────
alforce_add_convert(gap_separate_module_proc_use_assoc separate_proc_mod.f90 separate_proc_sub.f90 driver.f90)

# ── 3) C++ executable (all three converted) ─────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/separate_proc_mod.cpp"
    "${GEN_DIR}/separate_proc_sub.cpp"
    "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_separate_module_proc_use_assoc_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_separate_module_proc_use_assoc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_separate_module_proc_use_assoc_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_separate_module_proc_use_assoc_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_separate_module_proc_use_assoc_cpp f2c_gap_separate_module_proc_use_assoc_convert)
add_dependencies(all_cpp f2c_gap_separate_module_proc_use_assoc_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_separate_module_proc_use_assoc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_separate_module_proc_use_assoc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_separate_module_proc_use_assoc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
