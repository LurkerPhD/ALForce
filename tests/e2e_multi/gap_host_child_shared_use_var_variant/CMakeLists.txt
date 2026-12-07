# gap_host_child_shared_use_var_variant — discriminating variant: a CONTAINS
# child whose OWN `USE <mod>, ONLY: my_arr => arr` RE-IMPORTS (with USE-rename)
# a module array the HOST also imports (host association).  The child lowers
# to a lambda; its own-USE import overlaps the host's (same (module, arr)), so
# host association binds it ONCE in the host scope and the child's references
# fall through to the HOST's alias (gap_host_child_shared_use_var fix).
#
# The WRITE implied-DO references the renamed child spelling my_arr, whose
# bare-C-array capture must therefore name the HOST alias `arr` (`[=, &arr]`),
# not the child spelling — otherwise 'my_arr' was not declared in this scope.
#
# sub.f90 is converted to C++; mod.f90 and driver.f90 stay native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_host_child_shared_use_var_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_host_child_shared_use_var_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_host_child_shared_use_var_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_host_child_shared_use_var_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_host_child_shared_use_var_variant sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_host_child_shared_use_var_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_host_child_shared_use_var_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_host_child_shared_use_var_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_host_child_shared_use_var_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_host_child_shared_use_var_variant_cpp f2c_gap_host_child_shared_use_var_variant_convert)
add_dependencies(all_cpp f2c_gap_host_child_shared_use_var_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_host_child_shared_use_var_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_host_child_shared_use_var_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_host_child_shared_use_var_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
