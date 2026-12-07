# gap_module_param_unfoldable_initializer_variant — the DISCRIMINATING variant:
# the same un-foldable MODULE PARAMETER, but read BOTH ways.
#
#   * sub.f90      — a cross-file USE consumer, which must INLINE the value;
#   * show_params  — a CONTAINS child of the defining module itself, which
#                    reads the module's own definition of the constant.
#
# The proxy fix this file exists to reject is "make the consumer stop emitting
# an undeclared name": it passes the base case (that case's consumer only ever
# inlines values, so the module's own `= {}` object is never read) while the
# module still defines its constant as 0 — and `show_params` then prints 0
# where gfortran prints the folded value.  The two reads must AGREE, which is
# exactly the property that the one-authority fix (the declaration IS the
# constant's value, in both scopes) provides and a consumer-only fix does not.
#
# driver stays Fortran and prints both halves, so the DIFF is decided by the
# values, not by a compile error.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

# ── 1) Fortran executable (reference) ─────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_param_unfoldable_initializer_variant")
add_executable(f2c_gap_module_param_unfoldable_initializer_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_param_unfoldable_initializer_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target (mod.f90 + sub.f90 → C++) ────────────────
alforce_add_convert(gap_module_param_unfoldable_initializer_variant mod.f90 sub.f90)

# ── 3) C++ executable: native driver + mod.cpp + sub.cpp.
#       The driver (Fortran) calls the module's own show_params and the
#       cross-file consumer; the DIFF is decided by the printed values, so a
#       fix that only makes the consumer compile cannot pass this case.
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_param_unfoldable_initializer_variant_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_param_unfoldable_initializer_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_param_unfoldable_initializer_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_param_unfoldable_initializer_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_param_unfoldable_initializer_variant_cpp
                 f2c_gap_module_param_unfoldable_initializer_variant_convert)
add_dependencies(all_fortran f2c_gap_module_param_unfoldable_initializer_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_param_unfoldable_initializer_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_param_unfoldable_initializer_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_param_unfoldable_initializer_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_param_unfoldable_initializer_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
