# gap_module_stub_char_len_inquiry_variant — discriminating variant: the
# module stub serializer must wrap a LEN() inquiry length in LEN(...) while
# leaving a USE-imported INTEGER named-constant length bare.
#
# gap_mod_def.f90 (MODULE GAP_MOD) declares an allocatable CHARACTER array
# whose length is a LEN() inquiry on a CHARACTER entity imported from
# GAP_LEN_PARAM, plus a second array whose length is a plain USE-imported
# INTEGER named constant:
#
#   USE GAP_LEN_PARAM, ONLY : TSET_CHR_LEN, NCHARS
#   CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
#   CHARACTER(len=NCHARS), ALLOCATABLE :: TITL(:)
#
# Both modules are converted to C++ (mirroring MYSTRAN DOF_TABLES.f90 and
# SCONTR.f03).  step6_transpile._module_decl_to_fortran serializes the
# declarations back to the stub .mod.  The base-case fix (see
# gap_module_stub_char_len_inquiry) keys on the parser's `length_inquiry`
# flag: True → emit `len=LEN(<name>)`, False → emit `len=<name>`.
#
# This variant discriminates the two obvious proxy fixes:
#   - unconditional `LEN(<name>)` wrap: gfortran rejects
#     `CHARACTER(len=LEN(NCHARS))` ("The argument to the LEN intrinsic
#     function must be a CHARACTER") → gap_mod.mod never emitted → main.f90
#     BUILD_FAIL, so the proxy fails here even though it passes the base.
#   - hardcoded name special-case on TSET_CHR_LEN: NCHARS would be wrapped
#     (same gfortran error), and any other LEN() target name would be left
#     bare — the authoritative discriminator is the flag, not the name.
#
# Fortran:   PASS (prints variant_ok / OK / ABCD)
# deepf2c:   FAIL before fix (BUILD_FAIL — stub compile error), PASS after.

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 gap_mod_def.f90 gap_len_param_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_char_len_inquiry_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_stub_char_len_inquiry_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_stub_char_len_inquiry_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_char_len_inquiry_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — gap_mod_def.f90 + gap_len_param_mod.f90
#        → C++, per f2c_convert.txt) ──
deepf2c_add_convert(gap_module_stub_char_len_inquiry_variant ${FORT_SRCS})

# ── 3) C++ executable (main.f90 native, gap_mod_def.cpp C++) — main.f90
#        USEs GAP_MOD, ONLY: TSET, TITL; the .mod it resolves on the include
#        path (GEN_DIR) is the STUB compiled by the pipeline → stub compile
#        failure → gfortran BUILD_FAIL ─
set(GENERATED_CPP "${GEN_DIR}/gap_mod_def.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_char_len_inquiry_variant_cpp
    main.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_char_len_inquiry_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_char_len_inquiry_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_char_len_inquiry_variant_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_char_len_inquiry_variant_cpp f2c_gap_module_stub_char_len_inquiry_variant_convert)
add_dependencies(all_cpp f2c_gap_module_stub_char_len_inquiry_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_char_len_inquiry_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_char_len_inquiry_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_char_len_inquiry_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
