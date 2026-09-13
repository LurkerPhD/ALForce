# gap_module_proc_rename_owner — two renamed imports of the SAME module
# procedure name, each owned by a different module.
#
#   use a_m, only: shared_a => shared
#   use b_m, only: shared_b => shared
#   k  = shared_a(x)      -> __a_m_MOD_shared
#   k2 = shared_b(x)      -> __b_m_MOD_shared   (verified with gfortran: nm -u)
#
# Only consumer.f90 is converted; a_m.f90 and b_m.f90 stay native Fortran — the
# shape MYSTRAN's mixed build has, and the shape in which module_proc_map is
# assembled by iterating a set.
#
# Baseline: FAIL (DIFF) — both calls resolve to ONE module, and which one
# depends on PYTHONHASHSEED.  See consumer.f90.

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 a_m.f90 b_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_proc_rename_owner")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_proc_rename_owner_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_proc_rename_owner_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_proc_rename_owner_${FC_COMPILER})

# ── 2) Convert target (pipeline — only consumer.f90 → C++) ──────
deepf2c_add_convert(gap_module_proc_rename_owner ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + a_m.f90 + b_m.f90 native) ──
# a_m/b_m are compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_proc_rename_owner_cpp
    driver.f90 ${GENERATED_CPP} a_m.f90 b_m.f90)
set_target_properties(f2c_gap_module_proc_rename_owner_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_proc_rename_owner_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_proc_rename_owner_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_proc_rename_owner_cpp f2c_gap_module_proc_rename_owner_convert)
add_dependencies(all_cpp f2c_gap_module_proc_rename_owner_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_proc_rename_owner"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_proc_rename_owner" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_proc_rename_owner" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
