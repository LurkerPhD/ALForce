# gap_module_stub_char_len_inquiry — module stub drops the LEN() wrapper on
# a CHARACTER length declared via `CHARACTER(LEN(<char entity>))`.
#
# gap_mod_def.f90 (MODULE GAP_MOD) declares an allocatable CHARACTER array
# whose length is a LEN() inquiry on a CHARACTER entity imported from
# GAP_LEN_PARAM:
#
#   USE GAP_LEN_PARAM, ONLY : TSET_CHR_LEN
#   CHARACTER(LEN(TSET_CHR_LEN)), ALLOCATABLE :: TSET(:,:)
#
# Both modules are converted to C++ (mirroring MYSTRAN Modules/DOF_TABLES.f90
# and SCONTR.f03 both converted).  step6_transpile._module_decl_to_fortran
# serializes the declaration back to the stub .mod but ignores the
# `length_inquiry` flag (AST: length_inquiry=true, length_name=TSET_CHR_LEN),
# emitting `CHARACTER(len=TSET_CHR_LEN)` — the LEN() wrapper is lost.  Since
# TSET_CHR_LEN is a CHARACTER entity, gfortran rejects the stub:
#
#   Error: Expression at (1) must be of INTEGER type, found CHARACTER
#
# so gap_mod.mod is never produced; main.f90 (native Fortran, mirrors the
# MYSTRAN Interfaces files consumers) then fails with:
#
#   Fatal Error: Cannot open module file 'gap_mod.mod'
#
# Mirrors bisect log 041.log: every Interfaces files fails with `Cannot open
# module file 'dof_tables.mod'` because dof_tables_stub.f90 emitted
# `CHARACTER(len=TSET_CHR_LEN)` and failed to compile.
#
# Fortran:   PASS (prints gap_module_stub_char_len_inquiry_ok / OK)
# deepf2c:   FAIL (BUILD_FAIL — gfortran compiling main.f90 cannot find
#                  gap_mod.mod, the stub compile failed)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 gap_mod_def.f90 gap_len_param_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_char_len_inquiry")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_stub_char_len_inquiry_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_stub_char_len_inquiry_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_char_len_inquiry_${FC_COMPILER})

# ── 2) Convert target (pipeline — gap_mod_def.f90 + gap_len_param_mod.f90
#        → C++, per f2c_convert.txt) ──
deepf2c_add_convert(gap_module_stub_char_len_inquiry ${FORT_SRCS})

# ── 3) C++ executable (main.f90 native, gap_mod_def.cpp C++) — main.f90
#        USEs GAP_MOD, ONLY: TSET; the .mod it resolves on the include path
#        (GEN_DIR) is the STUB compiled by the pipeline → stub compile failed
#        → gfortran BUILD_FAIL ─
set(GENERATED_CPP "${GEN_DIR}/gap_mod_def.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_char_len_inquiry_cpp
    main.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_char_len_inquiry_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_char_len_inquiry_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_char_len_inquiry_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_char_len_inquiry_cpp f2c_gap_module_stub_char_len_inquiry_convert)
add_dependencies(all_cpp f2c_gap_module_stub_char_len_inquiry_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_char_len_inquiry"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_char_len_inquiry" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_char_len_inquiry" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
