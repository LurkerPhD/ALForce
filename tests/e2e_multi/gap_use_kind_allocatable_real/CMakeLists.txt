# gap_use_kind_allocatable_real — a module ALLOCATABLE deferred-shape
# REAL(DOUBLE) array (mod.f90) whose DOUBLE kind is USE-imported from
# kind_mod.f90.  alforce re-parses the module source and reads only
# Declaration.kind (=0) instead of resolving kind_name="DOUBLE", so ME's
# element type becomes f2c_real (4-byte float) while the native storage is
# 8-byte REAL*8 → the generated sub.cpp accesses ME with the wrong element
# size and corrupts it (DIFF).
#
# alforce:   FAIL (DIFF — C++ corrupts ME, prints FAIL + garbage)
# Fortran:   PASS (prints PASS, 2.0, 4.0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 kind_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_kind_allocatable_real")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_use_kind_allocatable_real_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_kind_allocatable_real_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_use_kind_allocatable_real_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
#    kind_mod.f90 and mod.f90 are passed to the pipeline so ModuleUsePass can
#    re-parse the module source and resolve ME's type (the trigger).
alforce_add_convert(gap_use_kind_allocatable_real kind_mod.f90 mod.f90 sub.f90)

# ── 3) C++ executable (driver + kind_mod + mod native, sub.cpp C++) ──
#    kind_mod.f90 and mod.f90 are compiled natively in the mixed build even
#    though they are in the convert list, mirroring the production mixed build
#    (PENTIUM_II_KIND / MODEL_STUF stay native while EXPAND_MASS_DOFS.f90 is
#    converted).  mod.f90 is compiled into both targets → each writes its own
#    .mod, so the module directories MUST differ or ninja reports "multiple
#    rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_use_kind_allocatable_real_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 kind_mod.f90)
set_target_properties(f2c_gap_use_kind_allocatable_real_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_use_kind_allocatable_real_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_use_kind_allocatable_real_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_use_kind_allocatable_real_cpp f2c_gap_use_kind_allocatable_real_convert)
add_dependencies(all_cpp f2c_gap_use_kind_allocatable_real_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_kind_allocatable_real"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_kind_allocatable_real" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_kind_allocatable_real" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
