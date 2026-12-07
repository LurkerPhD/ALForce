# gap_module_var_param_shadow — a MODULE whose module-level variable names
# collide (case-insensitively) with a *different* converted file's
# file-scope PARAMETER (NCOL / ZERO / ONE here, mirroring LSQ_MYSTRAN.f90's
# nobs/ncol/r_dim + zero/one vs. ELMDIS.f90's PARAMETER NCOL and
# CONSTANTS_1.f90's PARAMETER ZERO/ONE).  The module also carries LOGICAL
# SAVE vars initialized with .false. and REAL(8) SAVE vars initialized with
# 0.0_dp kind literals, mirroring Modules/LSQ_MYSTRAN.f90 in the MYSTRAN
# mixed build.
#
# The original src/ gap (colliding module-variable definitions dropped from
# the generated .cpp; `False` / `_dp` literals emitting as undeclared C++
# identifiers) is fixed.  The module is converted to C++ (mod.cpp), so the
# native driver.f90's `use MIN_LSQ` needs min_lsq.mod — which the pipeline
# no longer emits (module stub mechanism removed) — supplied here by the
# mod-only target (section 3.5).
#
# Fortran:   PASS (prints PASS)
# alforce:   FAIL (see section 3.5 comment for the exact failure mode)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 shadow.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_var_param_shadow")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_var_param_shadow_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_var_param_shadow_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_var_param_shadow_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + shadow.f90 → C++) ─
alforce_add_convert(gap_module_var_param_shadow mod.f90 shadow.f90)

# ── 3) C++ executable (driver.f90 native, mod.cpp + shadow.cpp C++) ─
# mod.f90 is NOT compiled natively in this target, so the only
# min_lsq.mod on the include path is the mod-only target's output in
# "${GEN_DIR}/mod_cpp" (section 3.5).  The target's
# Fortran_MODULE_DIRECTORY ("${GEN_DIR}/mod_cpp") doubles as the driver
# compile's module include dir, so CMake orders driver.f90 after the .mod
# output via the OBJECT_DEPENDS below.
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
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_var_param_shadow_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_var_param_shadow_cpp f2c_gap_module_var_param_shadow_convert)
add_dependencies(all_cpp f2c_gap_module_var_param_shadow_cpp)

# ── 3.5) Mod-only target: emit min_lsq.mod for the converted module ──
#    Compile-only, never linked: the pipeline no longer emits .mod for
#    converted modules (module stub mechanism removed), so the native
#    driver's `use MIN_LSQ` would fail with "Cannot open module file
#    'min_lsq.mod'".  mod.f90 is compiled here to the driver's module
#    directory, but the object file is NOT linked — mod.cpp provides the
#    module variables/subroutines via F2C_ABI_MODULE (same mangled names
#    the Fortran object would produce, so linking both would duplicate
#    them).  What remains under test: mod.cpp/shadow.cpp must make
#    ncol/nobs/initialized + SHADOW_PARAMS resolvable (module-variable
#    PARAMETER-collision / LOGICAL / REAL(8) SAVE-literal handling) with
#    no native module object in the link.
set(MODONLY_OUT "${GEN_DIR}/mod_cpp/min_lsq.mod")
separate_arguments(_F2C_FORT_FLAGS_LIST UNIX_COMMAND "${F2C_FORT_FLAGS}")
add_custom_command(
    OUTPUT ${MODONLY_OUT}
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}/mod_cpp"
    COMMAND ${CMAKE_Fortran_COMPILER} ${_F2C_FORT_FLAGS_LIST}
        ${FORT_MOD_PREFIX} "${GEN_DIR}/mod_cpp"
        -c "${CMAKE_CURRENT_SOURCE_DIR}/mod.f90"
        -o "${GEN_DIR}/mod_cpp/mod_modonly.o"
    DEPENDS "${CMAKE_CURRENT_SOURCE_DIR}/mod.f90"
    COMMENT "[f2c] gap_module_var_param_shadow mod-only .mod emit")
add_custom_target(f2c_gap_module_var_param_shadow_modonly
    DEPENDS ${MODONLY_OUT})
add_dependencies(f2c_gap_module_var_param_shadow_cpp
    f2c_gap_module_var_param_shadow_modonly)
# Ninja orders the executable's driver.f90.o against the .mod output only
# through an explicit file-level edge (the target-level add_dependencies
# above alone does not order sub-edges); OBJECT_DEPENDS pins the driver
# compile to the .mod file this target emits.
set_property(SOURCE driver.f90 APPEND PROPERTY
    OBJECT_DEPENDS ${MODONLY_OUT})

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
