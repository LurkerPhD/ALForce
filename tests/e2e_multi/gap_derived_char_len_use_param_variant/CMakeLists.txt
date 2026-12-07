# gap_derived_char_len_use_param_variant — a NATIVE module (var_eig_mod)
# defines a derived type whose CHARACTER members use a USE-imported length
# PARAMETER (JCARD_LEN); a converted subroutine writes a module variable of
# that type.  Mirrors MODEL_STUF.f03 staying native in the MYSTRAN mixed
# build while BD_EIGRL.f90 is converted.
#
# Only sub.f90 is converted (f2c_convert.txt lists sub.f90 alone), so
# var_eig_mod / var_scontr_mod stay NATIVE Fortran and ModuleUsePass treats
# them as EXTERNAL modules.  The struct body sub.cpp compiles against is
# re-emitted from the external-module snapshot — the discriminating path a
# converted-only fix (CharLenResolutionPass handling HirStructureDef) never
# touches.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 scontr_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_char_len_use_param_variant")

# ── 1) Fortran reference executable (all native Fortran) ─────────
add_executable(f2c_gap_derived_char_len_use_param_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_char_len_use_param_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_char_len_use_param_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — sub.f90 only; f2c_convert.txt) ──
#    mod.f90 + scontr_mod.f90 are passed so the pipeline can locate them for
#    external-module scanning, but only sub.f90 (listed in f2c_convert.txt)
#    is actually converted, so both modules stay EXTERNAL (native Fortran).
alforce_add_convert(gap_derived_char_len_use_param_variant mod.f90 scontr_mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 + scontr_mod.f90 native,
#        sub.cpp C++) ─────────────────────────────────────────────
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_char_len_use_param_variant_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 scontr_mod.f90)
set_target_properties(f2c_gap_derived_char_len_use_param_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_char_len_use_param_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_char_len_use_param_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_char_len_use_param_variant_cpp f2c_gap_derived_char_len_use_param_variant_convert)
add_dependencies(all_cpp f2c_gap_derived_char_len_use_param_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_char_len_use_param_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_char_len_use_param_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_char_len_use_param_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
