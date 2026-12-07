# gap_char_len_inquiry_3 — CHARACTER(LEN(<external char var>)) length mapped
# to f2c::fstring<1> when the length source carries a cross-module length
# expression and the consumer unit is processed before the provider unit.
#
#   kind_m.f90   MODULE KIND_M  (INTEGER, PARAMETER :: BYTE = 1)
#   scontr_m.f90 MODULE SCONTR_M (CHARACTER(2*BYTE) :: TSET_CHR_LEN)
#   dof_m.f90    MODULE DOF_M    (CHARACTER(LEN(TSET_CHR_LEN)) :: TSET) + driver
#
# All files converted to C++ — mirrors the MYSTRAN full-project conversion,
# where PENTIUM_II_KIND.f90 / SCONTR.f03 / DOF_TABLES.f90 / WRITE_TSET.f90
# are all converted together and the cross-file USE path applies.  dof_m.f90
# must sort before scontr_m.f90 (it does: d < s) for the DIFF to reproduce.
#
# Fortran:   PASS (A2 prints 2-char fields 'SG SB L' then 'PASS')
# alforce:   FAIL (DIFF — TSET is f2c::fstring<1>, A2 prints 1-char fields)
#
# See header comments in kind_m.f90 / scontr_m.f90 / dof_m.f90 for the
# root-cause chain.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS kind_m.f90 scontr_m.f90 dof_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_len_inquiry_3")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_len_inquiry_3_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_len_inquiry_3_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_len_inquiry_3_${FC_COMPILER})

# ── 2) Convert target (pipeline — ALL files → C++) ─────────────
alforce_add_convert(gap_char_len_inquiry_3 kind_m.f90 scontr_m.f90 dof_m.f90)

# ── 3) C++ executable (all .cpp) ───────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/kind_m.cpp"
    "${GEN_DIR}/scontr_m.cpp"
    "${GEN_DIR}/dof_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_len_inquiry_3_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_char_len_inquiry_3_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_char_len_inquiry_3_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_len_inquiry_3_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_len_inquiry_3_cpp f2c_gap_char_len_inquiry_3_convert)
add_dependencies(all_cpp f2c_gap_char_len_inquiry_3_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_len_inquiry_3"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_len_inquiry_3" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_len_inquiry_3" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
