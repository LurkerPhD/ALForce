# gap_module_proc_rename_owner — two renamed imports of the SAME module
# procedure name, each owned by a different module.
#
#   use a_m, only: calca => compute
#   use b_m, only: calcb => compute
#   k  = calca(x)         -> __a_m_MOD_compute
#   k2 = calcb(x)         -> __b_m_MOD_compute   (verified with gfortran: nm -u)
#
# consumer.f90 and BOTH modules are converted (so each module procedure's
# return type comes from its own declaration rather than the implicit rule);
# driver.f90 stays native Fortran.  The native-module build is the shape in
# which module_proc_map is assembled by iterating a set — the fixture converts
# the modules so the OWNER question is isolated from the separate, pre-existing
# implicit-typing behaviour a native module would introduce.
#
# Baseline: FAIL (DIFF) — both calls resolve to ONE module, and which one
# depends on PYTHONHASHSEED.  See consumer.f90.

# FIXTURE NOTE: the module bodies must declare the functions with a REAL
# result so the reference and the conversion agree on the return type...

# (the names are `compute`, not something starting with i-n, because a name
# with no visible declaration types through the implicit I..N rule — a
# separate, pre-existing behaviour, not this finding.)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 a_m.f90 b_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_proc_rename_owner")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_proc_rename_owner_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_proc_rename_owner_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_proc_rename_owner_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + both modules → C++) ──
alforce_add_convert(gap_module_proc_rename_owner ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 native, consumer.cpp + modules C++) ──
# a_m/b_m are compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp" "${GEN_DIR}/a_m.cpp" "${GEN_DIR}/b_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_proc_rename_owner_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_proc_rename_owner_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_proc_rename_owner_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_proc_rename_owner_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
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
