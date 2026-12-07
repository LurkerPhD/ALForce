# gap_proc_name_shadows_module_array_variant — discriminating variant: the
# shadowed module array's COLUMN SECTION write must land in the real data.
#
# Same shadowing setup as gap_proc_name_shadows_module_array (module
# procedure GRID in bandit_mod vs mdata's ALLOCATABLE grid(:,:)), but the
# driver never CALLs anything — it only writes column sections
# ``grid(:,1) = (/3,1,2/)`` and reads the elements back.  Proxy fixes that
# teach only one consumer about the shadowed name fail here:
#   - teaching call_abi_classifier to return "array" (without fixing the
#     symbol-table installation) leaves grid's unit-scope symbol as the
#     global procedure: ``_lower_row_col_slice`` sees ``sym.dimensions``
#     empty, falls into the 1-D slice-constructor path and emits
#     ``grid.slice({1,1}) = {3,1,2}`` (drops the column index, writes only
#     element (1,1)) → "3 0 0" against Fortran's "3 1 2" — a DIFF.
#   - fixing only the symbol-table installation (not the descriptor
#     column-section path) hits the same wrong 1-D slice → DIFF.
# The root-cause fix (install the module variable's real symbol AND lower
# the descriptor column-section write through the same .slice() authority
# as the read path) passes.
#
# alforce (proxy fix): DIFF — column section dropped
# alforce (root fix):  PASS (prints "3 1 2" / "30 10 20")
# Fortran:              PASS

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 mod.f90 bandit_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_proc_name_shadows_module_array_variant")

# ── 1) Fortran reference executable (all Fortran) ─────────────
add_executable(f2c_gap_proc_name_shadows_module_array_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_proc_name_shadows_module_array_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")

# ── 2) Convert target (pipeline — all files → C++) ──
alforce_add_convert(gap_proc_name_shadows_module_array_variant main.f90 mod.f90 bandit_mod.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all converted files) ──────────────
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/bandit_mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_proc_name_shadows_module_array_variant_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_proc_name_shadows_module_array_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_proc_name_shadows_module_array_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_proc_name_shadows_module_array_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_proc_name_shadows_module_array_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_proc_name_shadows_module_array_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_proc_name_shadows_module_array_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_proc_name_shadows_module_array_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_proc_name_shadows_module_array_variant" PROPERTIES
    TIMEOUT 120
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
