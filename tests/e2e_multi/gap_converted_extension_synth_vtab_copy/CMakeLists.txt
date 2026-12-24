# gap_converted_extension_synth_vtab_copy — converted extension type passed as
# class(base_t) actual into native Fortran code that executes
# `allocate(copy, source=src)`.
#
# When the extension module is converted to C++ while the abstract base module
# remains native Fortran, the native gfortran vtable symbol for the extension
# type is unresolved (weak extern -> null).  alforce's runtime synthesizes a
# gfortran vtable in `poly_gfortran_synth_vtab`
# (`src/alforce/runtime/f2c_class_desc.h:1049-1052`), which leaves `_def_init`,
# `_copy`, `_final`, and `_deallocate` set to nullptr.  Native gfortran lowers
# `allocate(copy, source=src)` to `call *0x20(%vptr)` (`_copy`), causing an
# immediate SIGSEGV at address 0x0.
#
# Source: benchmark/035-dftbplus/dftbplus/test/src/dftbp/api/testers/extchargepotgen.f90
#         + src/dftbp/dftbplus/qdepextpotgen.f90
#         + src/dftbp/api/api.F90:663 (`allocate(extPotGenWrapper%instance, source=extPotGen)`)
# Prod cycle: test/src/dftbp/api/testers/extchargepotgen.f90
#   (CRASHED: api_qdepextpot SIGSEGV at 0x0 in dftbp_api::tdftbplus_setqdepextpotgen)
#
# Fortran:   PASS (all 4 configs)
# alforce:   FAIL (SIGSEGV calling null vtab->_copy at offset 0x20)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 conv_ext.f90 native_base_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_converted_extension_synth_vtab_copy")

# ── 1) Fortran reference executable ────────────────────────────
add_executable(f2c_gap_converted_extension_synth_vtab_copy_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_converted_extension_synth_vtab_copy_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_converted_extension_synth_vtab_copy_${FC_COMPILER})

# ── 2) Convert target ──────────────────────────────────────────
alforce_add_convert(gap_converted_extension_synth_vtab_copy
    conv_ext.f90 native_base_mod.f90 driver.f90)

# ── 3) C++ executable: native Fortran base module + generated extension ──
set(GENERATED_CPP "${GEN_DIR}/conv_ext.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_converted_extension_synth_vtab_copy_cpp
    driver.f90 native_base_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_converted_extension_synth_vtab_copy_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_converted_extension_synth_vtab_copy_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_converted_extension_synth_vtab_copy_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_converted_extension_synth_vtab_copy_cpp
    f2c_gap_converted_extension_synth_vtab_copy_convert)
add_dependencies(all_cpp f2c_gap_converted_extension_synth_vtab_copy_cpp)

# ── 4) CTest ───────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_converted_extension_synth_vtab_copy"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_converted_extension_synth_vtab_copy" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_converted_extension_synth_vtab_copy" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
