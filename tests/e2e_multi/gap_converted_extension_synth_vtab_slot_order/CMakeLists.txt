# gap_converted_extension_synth_vtab_slot_order — converted extension type
# passed as class(base_t) actual into native dispatch; base_t has multiple
# bindings whose gfortran vtable slot order differs from declaration order,
# so alforce's synthetic vtable dispatches the wrong binding.
#
# Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90
#         + multicharge/charge.f90 (get_charges line 77)
#         + test/unit/test_dftd4.f90 (failing_eeq_model)
# Prod cycle: test/unit/test_dftd4.f90 (CRASHED in "Hessian charge failure")
#
# Fortran:   PASS (all 4 configs)
# alforce:   FAIL (DIFF: native `self%alpha` lands on synthetic slot of beta)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 conv_ext.f90 native_base_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_converted_extension_synth_vtab_slot_order")

# ── 1) Fortran reference executable ────────────────────────────
add_executable(f2c_gap_converted_extension_synth_vtab_slot_order_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_converted_extension_synth_vtab_slot_order_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_converted_extension_synth_vtab_slot_order_${FC_COMPILER})

# ── 2) Convert target ──────────────────────────────────────────
alforce_add_convert(gap_converted_extension_synth_vtab_slot_order
    conv_ext.f90 native_base_mod.f90 driver.f90)

# ── 3) C++ executable: native Fortran base module + generated extension ──
set(GENERATED_CPP "${GEN_DIR}/conv_ext.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_converted_extension_synth_vtab_slot_order_cpp
    driver.f90 native_base_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_converted_extension_synth_vtab_slot_order_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_converted_extension_synth_vtab_slot_order_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_converted_extension_synth_vtab_slot_order_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_converted_extension_synth_vtab_slot_order_cpp
    f2c_gap_converted_extension_synth_vtab_slot_order_convert)
add_dependencies(all_cpp f2c_gap_converted_extension_synth_vtab_slot_order_cpp)

# ── 4) CTest ───────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_converted_extension_synth_vtab_slot_order"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_converted_extension_synth_vtab_slot_order" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_converted_extension_synth_vtab_slot_order" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
