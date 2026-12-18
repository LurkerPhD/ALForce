# gap_converted_extension_synth_vtab_deferred_order — converted extension type
# passed as class(base_t) actual into native dispatch; base_t has concrete
# bindings (solve, local) whose gfortran vtable slots are known, plus several
# DEFERRED bindings whose slots are unknown from the parent vtable alone.
# alforce's synthetic vtable falls back to declaration order in those slots,
# which disagrees with gfortran's native slot order, so the native
# `self%update` call dispatches get_x instead.
#
# Source: benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/model/type.F90
#         + multicharge/model/eeq.f90 (converted while type.F90 stays native)
# Prod cycle: build/_deps/multicharge-src/src/multicharge/model/eeq.f90
#   (CRASHED: native solve's `self%update` enters get_coulomb_derivs)
#
# Fortran:   PASS (all 4 configs)
# alforce:   FAIL (DIFF / wrong binding: native `self%update` lands on get_x)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 conv_ext.f90 native_base_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_converted_extension_synth_vtab_deferred_order")

# ── 1) Fortran reference executable ────────────────────────────
add_executable(f2c_gap_converted_extension_synth_vtab_deferred_order_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_converted_extension_synth_vtab_deferred_order_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_converted_extension_synth_vtab_deferred_order_${FC_COMPILER})

# ── 2) Convert target ──────────────────────────────────────────
alforce_add_convert(gap_converted_extension_synth_vtab_deferred_order
    conv_ext.f90 native_base_mod.f90 driver.f90)

# ── 3) C++ executable: native Fortran base module + generated extension ──
set(GENERATED_CPP "${GEN_DIR}/conv_ext.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_converted_extension_synth_vtab_deferred_order_cpp
    driver.f90 native_base_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_converted_extension_synth_vtab_deferred_order_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_converted_extension_synth_vtab_deferred_order_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_converted_extension_synth_vtab_deferred_order_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_converted_extension_synth_vtab_deferred_order_cpp
    f2c_gap_converted_extension_synth_vtab_deferred_order_convert)
add_dependencies(all_cpp f2c_gap_converted_extension_synth_vtab_deferred_order_cpp)

# ── 4) CTest ───────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_converted_extension_synth_vtab_deferred_order"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_converted_extension_synth_vtab_deferred_order" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_converted_extension_synth_vtab_deferred_order" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
