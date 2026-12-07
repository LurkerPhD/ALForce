# gap_rename_reexport_declared_name_variant — discriminating variant for
# gap_rename_reexport_declared_name.
#
# Same defect, TWO renamed re-export hops instead of one.  The base case can
# be satisfied by a fix that re-derives the declaring spelling one hop at a
# time (from the immediately used module's own USE-rename pairs); this case
# cannot — the reference site spells the storage `x`, the intermediate
# spellings are `w` then `v`, and only the transitive declaring spelling
# (`F2C_ABI_MODULE(gap_reexp_var_m1, v)`) names the symbol the converted
# v1.cpp defines.  Recorded in the export-set entry by
# ``_build_converted_module_exports`` and consumed by
# ``_record_external_module_imports``.
#
# Fortran: PASS (prints x=42 then x=7)
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS v1.f90 v2.f90 v3.f90 vmain.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_rename_reexport_declared_name_variant")

# ── 1) Fortran reference executable (all files native) ───
add_executable(f2c_gap_rename_reexport_declared_name_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_rename_reexport_declared_name_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)
add_dependencies(all_fortran f2c_gap_rename_reexport_declared_name_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_rename_reexport_declared_name_variant ${FORT_SRCS})

# ── 3) C++ executable (all files converted) ──────────────────
set(GENERATED_CPP
    "${GEN_DIR}/v1.cpp"
    "${GEN_DIR}/v2.cpp"
    "${GEN_DIR}/v3.cpp"
    "${GEN_DIR}/vmain.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_rename_reexport_declared_name_variant_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_rename_reexport_declared_name_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_rename_reexport_declared_name_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_rename_reexport_declared_name_variant_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_rename_reexport_declared_name_variant_cpp
    f2c_gap_rename_reexport_declared_name_variant_convert)
add_dependencies(all_cpp f2c_gap_rename_reexport_declared_name_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_rename_reexport_declared_name_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_rename_reexport_declared_name_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_rename_reexport_declared_name_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
