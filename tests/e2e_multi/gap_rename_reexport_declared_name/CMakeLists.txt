# gap_rename_reexport_declared_name — A1 (FINDINGS.md)
#
# The DECLARING spelling of a variable must survive a cross-file re-export
# chain.  m1 declares `v`; m2 reaches it through a renamed USE (`w => v`);
# main uses m2 and references `w`.  The generated C++ reference to the
# storage must name it by the spelling the DECLARING module uses (`v`),
# because that is the symbol the converted m1 defines.
#
# The defect is in ModuleUsePass's CROSS-FILE branch, which builds its
# ext_var_entries WITHOUT the "declared" key the same-TU branch writes, so
# the consumer falls back to the ACCESSIBLE name and emits
# F2C_ABI_MODULE(owner, <accessible name>) — a symbol no TU defines
# (undefined reference at C++ link).
#
# All three files are converted: m2 and main live in their OWN translation
# units, which is what takes the cross-file branch.  The existing
# gap_module_use_rename_* cases are single-file (same-TU branch) and cannot
# reach this defect.
#
# Fortran: PASS (gfortran -std=f2018 -pedantic-errors, prints w=42 then w=7)
# alforce: expected FAIL (undefined symbol at C++ link)
include(../../cmake/alforce_test.cmake)

set(FORT_SRCS m1.f90 m2.f90 main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_rename_reexport_declared_name")

# ── 1) Fortran reference executable (all three files native) ───
add_executable(f2c_gap_rename_reexport_declared_name_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_rename_reexport_declared_name_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)
add_dependencies(all_fortran f2c_gap_rename_reexport_declared_name_${FC_COMPILER})

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_rename_reexport_declared_name ${FORT_SRCS})

# ── 3) C++ executable (all files converted) ──────────────────
set(GENERATED_CPP
    "${GEN_DIR}/m1.cpp"
    "${GEN_DIR}/m2.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_rename_reexport_declared_name_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_rename_reexport_declared_name_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_rename_reexport_declared_name_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_rename_reexport_declared_name_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_rename_reexport_declared_name_cpp
    f2c_gap_rename_reexport_declared_name_convert)
add_dependencies(all_cpp f2c_gap_rename_reexport_declared_name_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_rename_reexport_declared_name"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_rename_reexport_declared_name" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_rename_reexport_declared_name" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
