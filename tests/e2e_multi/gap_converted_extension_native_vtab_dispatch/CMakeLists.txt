# gap_converted_extension_native_vtab_dispatch — converted extension type
# passed as a class(base_t) actual into a native-Fortran dispatch.
#
# Source: benchmark/027-dftd4/dftd4/test/unit/test_dftd4.f90 (failing_eeq_model)
#         + benchmark/027-dftd4/dftd4/build/_deps/multicharge-src/src/multicharge/charge.f90
# Prod cycle: test/unit/test_dftd4.f90 (CRASHED: SIGSEGV in
#   multicharge_charge::get_charges line 77 `call mchrg_model%local_charge(...)`)
#
# Fortran:   PASS (all 4 configs)
# alforce:   FAIL (SIGSEGV in native Fortran's class vtable dispatch)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 conv_ext.f90 native_base_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_converted_extension_native_vtab_dispatch")

# ── 1) Fortran reference executable (all three files native) ────
add_executable(f2c_gap_converted_extension_native_vtab_dispatch_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_converted_extension_native_vtab_dispatch_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_converted_extension_native_vtab_dispatch_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists conv_ext.f90 + native_base_mod.f90 ──
alforce_add_convert(gap_converted_extension_native_vtab_dispatch
    conv_ext.f90 native_base_mod.f90 driver.f90)

# ── 3) C++ executable: Fortran driver + native module + generated conv_ext.cpp ──
set(GENERATED_CPP "${GEN_DIR}/conv_ext.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_converted_extension_native_vtab_dispatch_cpp
    driver.f90 native_base_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_converted_extension_native_vtab_dispatch_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_converted_extension_native_vtab_dispatch_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_converted_extension_native_vtab_dispatch_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_converted_extension_native_vtab_dispatch_cpp
    f2c_gap_converted_extension_native_vtab_dispatch_convert)
add_dependencies(all_cpp f2c_gap_converted_extension_native_vtab_dispatch_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_converted_extension_native_vtab_dispatch"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_converted_extension_native_vtab_dispatch" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_converted_extension_native_vtab_dispatch" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
