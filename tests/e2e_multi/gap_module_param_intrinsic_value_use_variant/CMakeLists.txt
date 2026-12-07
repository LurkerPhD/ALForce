# gap_module_param_intrinsic_value_use_variant — DISCRIMINATING variant of
# gap_module_param_intrinsic_value_use.
#
# The base case pins the MECHANISM: a module PARAMETER whose initializer is a
# MODEL inquiry (``precision``) must fold, so a USE-importing consumer inlines
# its value instead of emitting an undeclared bare name.
#
# This variant pins the AXIS a plausible proxy fix would get wrong.
# ``_model_inquiry_value`` reads the ARGUMENT's type; when the argument is a
# literal whose kind is not spelled anywhere (``precision(1.0)``) the fold has
# to name a type itself, and the fold runs in ModuleUsePass — BEFORE expression
# type resolution — so the literal arrives with ``cpp_type is None``.  The
# obvious proxy is "the DECLARATION's type answers for every literal argument".
# It agrees with the base case only because the base case's declaration and its
# answer happen to be the same class; it is not the authority for the INQUIRY,
# which asks about its OWN argument.  Under the proxy this module's INTEGER
# constants stop folding and the consumer emits, measured:
#
#     f2c::write(6, ...), "nbase=", nbase, " pbase=", f2c::model_precision(1.0), ...
#     error: 'nbase' was not declared in this scope
#
# so the discriminator is repeated here under BOTH classes: the same inquiry
# declared INTEGER and REAL must fold to the same value, because the literal
# ``1.0`` decides it either way (6 in i4, 15 in i8).
#
# All four sources are Fortran so the reference is a real all-Fortran build;
# only mod.f90 + sub.f90 are converted.  The driver calls an EXTERNAL procedure
# rather than a module, so the mixed-build link needs no .mod from the
# converted side.
#
# Fortran: PASS
# alforce, proxy fix:  FAIL (BUILD_FAIL — bare `nbase`)
# alforce, correct fix: PASS

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_intrinsic_value_use_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_param_intrinsic_value_use_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_intrinsic_value_use_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")

# ── 2) Convert target (mod.f90 + sub.f90 → C++) ────────────────
alforce_add_convert(gap_module_param_intrinsic_value_use_variant mod.f90 sub.f90)

# ── 3) C++ executable: native driver + mod.cpp + sub.cpp ───────
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_intrinsic_value_use_variant_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_intrinsic_value_use_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_intrinsic_value_use_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_intrinsic_value_use_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_intrinsic_value_use_variant_cpp f2c_gap_module_param_intrinsic_value_use_variant_convert)
add_dependencies(all_fortran f2c_gap_module_param_intrinsic_value_use_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_param_intrinsic_value_use_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_intrinsic_value_use_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_intrinsic_value_use_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_intrinsic_value_use_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
