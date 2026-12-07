# gap_type_bound_call_on_reexported_type_variant — DISCRIMINATING variant of
# gap_type_bound_call_on_reexported_type.
#
# Same gap and same facade axis (a type obtained from a module that re-exports
# it, via a type-bound call), with ONE addition that separates the authority
# fix from the obvious proxy:
#
#   the DECLARING module also declares a SECOND public type (``other_t``) whose
#   binding is named ``vrt_pad``, the facade re-exports ONLY ``box_t``, and the
#   consumer calls a TOP-LEVEL external of that name.  Propagating the target
#   module's whole procedure set — or the bindings of structs this USE does not
#   import — leaks ``vrt_pad`` into ctx.module_proc_map, so the consumer's call
#   is mangled to ``__vrt_decl_MOD_vrt_pad`` and prints the module's marker
#   instead of the driver's.  The authority — a derived type travels with the
#   procedures it BINDS (F2018 12.5.1) and nothing else — keeps the external
#   external.
#
# Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_19.F90
#         + src/json_value_module.F90 (declares json_core)
#         + src/json_module.F90 (re-exports json_core via `use json_value_module`)
#
# alforce: FAIL before the fix — no vrt_use.cpp (error[H008]: untyped
#   HirMemberAccess); FAIL under the proxy fix above — DIFF, wrong pad marker.
# gfortran: OK (driver + consumer + facade + declaring module, all Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS vrt_driver.f90 vrt_use.f90 include/vrt_facade.f90 include/vrt_decl.f90)

# ── 1) Fortran executable (all four files native) ────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_type_bound_call_on_reexported_type_variant")
add_executable(f2c_gap_type_bound_call_on_reexported_type_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_type_bound_call_on_reexported_type_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target — f2c_convert.txt lists ONLY vrt_use.f90 ──
# include/vrt_decl.f90 and include/vrt_facade.f90 are NOT passed to the helper,
# so they stay visible on the include path while absent from the conversion
# set (scripts_v2/edd/dependency.py::producer_ready).
alforce_add_convert(gap_type_bound_call_on_reexported_type_variant vrt_use.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: Fortran driver + Fortran modules + generated .cpp ──
set(GENERATED_CPP "${GEN_DIR}/vrt_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_type_bound_call_on_reexported_type_variant_cpp
    vrt_driver.f90 include/vrt_facade.f90 include/vrt_decl.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_type_bound_call_on_reexported_type_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_type_bound_call_on_reexported_type_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_type_bound_call_on_reexported_type_variant_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_type_bound_call_on_reexported_type_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_type_bound_call_on_reexported_type_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_type_bound_call_on_reexported_type_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_type_bound_call_on_reexported_type_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_type_bound_call_on_reexported_type_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_type_bound_call_on_reexported_type_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
