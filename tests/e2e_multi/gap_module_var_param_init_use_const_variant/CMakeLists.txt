# gap_module_var_param_init_use_const_variant — discriminating variant of
# gap_module_var_param_init_use_const: the PARAMETER constants live in a
# DIFFERENT file's module (converted cross-TU modules), so a fix that only
# folds a module-variable initializer against this file's own file-scope
# PARAMETERs (ctx.param_globals) still emits `= {}` here.  The
# authoritative fold reads both ctx.param_globals (same-file PARAMETERs)
# and ctx.external_module_use (USE-imported, already-inlined literals).
#
# All three files are converted to C++ (no native driver), mirroring
# alt_ret_allcpp's all-converted layout; the C++ executable must print the
# same PASS as the pure-Fortran reference.
#
# Fortran:   PASS (prints PASS)
# alforce:   must print PASS (module variables keep Fortran defaults)

set(FORT_SRCS const_mod.f90 var_mod.f90 main.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_var_param_init_use_const_variant")

# ── 1) Fortran executable (reference) ──────────────────────────
add_executable(f2c_gap_module_var_param_init_use_const_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_var_param_init_use_const_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) C++ executable (all .cpp) ──────────────────────────────
add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_module_var_param_init_use_const_variant_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/const_mod.cpp" "${GEN_DIR}/var_mod.cpp" "${GEN_DIR}/main.cpp"
            -o "${GEN_DIR}/f2c_gap_module_var_param_init_use_const_variant_cpp" -lm
    DEPENDS "${GEN_DIR}/const_mod.cpp" "${GEN_DIR}/var_mod.cpp" "${GEN_DIR}/main.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_module_var_param_init_use_const_variant")
add_custom_target(f2c_gap_module_var_param_init_use_const_variant_cpp DEPENDS "${GEN_DIR}/f2c_gap_module_var_param_init_use_const_variant_cpp")

add_dependencies(all_fortran  f2c_gap_module_var_param_init_use_const_variant_${FC_COMPILER})
add_dependencies(all_cpp      f2c_gap_module_var_param_init_use_const_variant_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_module_var_param_init_use_const_variant const_mod.f90 var_mod.f90 main.f90)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_var_param_init_use_const_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_var_param_init_use_const_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_var_param_init_use_const_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
