# gap_derived_type_use_imported_kind — a DERIVED-TYPE member declared with a
# USE-imported kind (REAL(DOUBLE), DOUBLE=8 from gap_kind_mod.f90), mirroring
# MYSTRAN DERIVED_DATA_TYPES.f90's INT2_REAL1.  The module snapshot header
# maps the member to f2c_real (4-byte float) instead of f2c_r8 (8-byte
# double): the C++ struct is 12 B while gfortran's native layout is 16 B.
# In the MYSTRAN mixed build SPARSE_KGGD.cpp reads the Fortran-filled STF3
# with the wrong stride → SIGSEGV (105_one_statsub.bdf).  Here the converted
# consumer reads the native-filled A(:) with the wrong stride → DIFF.
#
# Fortran:   PASS (prints 1 11 1.500 / 2 12 3.000 / 3 13 4.500)
# alforce:   FAIL (DIFF — C++ consumer reads garbage past element 1)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_consumer.f90 gap_filler.f90 gap_derived_mod.f90 gap_kind_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_type_use_imported_kind")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_type_use_imported_kind_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_type_use_imported_kind_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_type_use_imported_kind_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 4 files) ─────────────────
alforce_add_convert(gap_derived_type_use_imported_kind ${FORT_SRCS})

# ── 3) C++ executable (modules + filler native, consumer.cpp C++) ──
#    The modules/filler stay native even though they are in the convert list,
#    mirroring the production mixed build.  gap_derived_mod.f90 is compiled
#    into both targets → each writes its own .mod, so the module directories
#    MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/gap_consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_type_use_imported_kind_cpp
    ${GENERATED_CPP} gap_filler.f90 gap_derived_mod.f90 gap_kind_mod.f90)
set_target_properties(f2c_gap_derived_type_use_imported_kind_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_type_use_imported_kind_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_type_use_imported_kind_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_type_use_imported_kind_cpp f2c_gap_derived_type_use_imported_kind_convert)
add_dependencies(all_cpp f2c_gap_derived_type_use_imported_kind_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_type_use_imported_kind"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_type_use_imported_kind" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_type_use_imported_kind" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
