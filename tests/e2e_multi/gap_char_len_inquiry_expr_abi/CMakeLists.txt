# gap_char_len_inquiry_expr_abi — CHARACTER array element length from
# LEN(<external char var>) where the length source's OWN length is a
# cross-module expression (2*BYTE).  consumer.f90 is converted to C++;
# kind_m.f90 / scontr_m.f90 / dof_m.f90 and driver.f90 stay native Fortran —
# exactly the WRITE_TSET.f90 / DOF_TABLES.f90 / SCONTR.f03 /
# PENTIUM_II_KIND.f90 split in the MYSTRAN mixed build.
#
# Fortran:   PASS (A2 prints 2-char fields 'SG SB L' then 'PASS')
# alforce:   FAIL (DIFF — generated C++ prints 1-char fields)
#
# See header comments in kind_m.f90 / scontr_m.f90 / dof_m.f90 /
# consumer.f90 for the root-cause chain.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 kind_m.f90 scontr_m.f90 dof_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_len_inquiry_expr_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_len_inquiry_expr_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_len_inquiry_expr_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_len_inquiry_expr_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — only consumer.f90 → C++) ──────
alforce_add_convert(gap_char_len_inquiry_expr_abi ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + modules native, consumer.cpp C++) ─
# kind_m/scontr_m/dof_m are compiled into both targets → each writes its own
# .mod, so the module directories MUST differ or ninja reports "multiple
# rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_len_inquiry_expr_abi_cpp
    driver.f90 ${GENERATED_CPP} kind_m.f90 scontr_m.f90 dof_m.f90)
set_target_properties(f2c_gap_char_len_inquiry_expr_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_len_inquiry_expr_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_len_inquiry_expr_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_len_inquiry_expr_abi_cpp f2c_gap_char_len_inquiry_expr_abi_convert)
add_dependencies(all_cpp f2c_gap_char_len_inquiry_expr_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_len_inquiry_expr_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_len_inquiry_expr_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_len_inquiry_expr_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
