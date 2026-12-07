# gap_internal_own_use_var_ido_write — an internal (CONTAINS) subroutine with
# its OWN `USE ... ONLY:` import of module arrays (t1m/t1t) referenced inside
# a WRITE implied-DO.  The internal subroutine lowers to a lambda whose scope
# lacks the local reference aliases for the own-USE module arrays, while the
# implied-DO capture logic emits `[=, &t1m]` (bare C arrays cannot be captured
# by value) → 't1m' was not declared in this scope → BUILD_FAIL, mirroring
# SHELL_ABD_MATRICES.cpp:265.
#
# sub.f90 is converted to C++; mod.f90 and driver.f90 stay native Fortran.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_internal_own_use_var_ido_write")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_internal_own_use_var_ido_write_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_internal_own_use_var_ido_write_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_internal_own_use_var_ido_write_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_internal_own_use_var_ido_write sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_internal_own_use_var_ido_write_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_internal_own_use_var_ido_write_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_internal_own_use_var_ido_write_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_internal_own_use_var_ido_write_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_internal_own_use_var_ido_write_cpp f2c_gap_internal_own_use_var_ido_write_convert)
add_dependencies(all_cpp f2c_gap_internal_own_use_var_ido_write_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_internal_own_use_var_ido_write"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_internal_own_use_var_ido_write" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_internal_own_use_var_ido_write" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
