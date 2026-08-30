# gap_module_var_param_shadow — a MODULE whose module-level variable names
# collide (case-insensitively) with a *different* converted file's
# file-scope PARAMETER (NCOL / ZERO / ONE here, mirroring LSQ_MYSTRAN.f90's
# nobs/ncol/r_dim + zero/one vs. ELMDIS.f90's PARAMETER NCOL and
# CONSTANTS_1.f90's PARAMETER ZERO/ONE).  The module-variable definitions
# for the colliding names are dropped from the generated .cpp:
#
#   f2c_integer F2C_ABI_MODULE(min_lsq, nobs) = {};
#   f2c_integer F2C_ABI_MODULE(min_lsq, r_dim) = {};   <- ncol missing
#   ...
#   static f2c_r8 vsmall = {};                          <- zero/one missing
#
# while CONTAINS-child bodies still reference the mangled symbol, so the
# .cpp fails to compile:
#
#   error: '__min_lsq_MOD_ncol' was not declared in this scope
#   error: 'zero' was not declared in this scope
#
# The module also carries LOGICAL SAVE vars initialized with .false. (they
# emit as the undeclared identifier `False`) and REAL(8) SAVE vars
# initialized with 0.0_dp (the _dp kind suffix is not a valid C++ literal),
# mirroring Modules/LSQ_MYSTRAN.f90 in the MYSTRAN mixed build.
#
# Fortran:   PASS (prints PASS)
# deepf2c:   FAIL (BUILD_FAIL — generated mod.cpp has undeclared
#                  symbols: False / _dp literal / missing ncol,zero,one /
#                  bare module-variable refs like d.deallocate())

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 shadow.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_var_param_shadow")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_var_param_shadow_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_var_param_shadow_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_var_param_shadow_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + shadow.f90 → C++) ─
deepf2c_add_convert(gap_module_var_param_shadow mod.f90 shadow.f90)

# ── 3) C++ executable (driver.f90 native, mod.cpp + shadow.cpp C++) ─
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/shadow.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_var_param_shadow_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_var_param_shadow_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_var_param_shadow_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_var_param_shadow_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_var_param_shadow_cpp f2c_gap_module_var_param_shadow_convert)
add_dependencies(all_cpp f2c_gap_module_var_param_shadow_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_var_param_shadow"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_var_param_shadow" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_var_param_shadow" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
