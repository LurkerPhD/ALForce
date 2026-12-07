# gap_char_len_inquiry — CHARACTER(LEN(<external char var>)) length mapped to 1
#
# sub_check.f90 is converted to C++; mod_a.f90 / mod_b.f90 (the modules
# defining cc_cmd and stre_opt) and driver.f90 stay native Fortran — exactly
# the SHELL_STRESS_OUTPUTS.f90 / CC_OUTPUT_DESCRIBERS.f90 / SCONTR.f03 split
# in the MYSTRAN mixed build.
#
# Fortran:   PASS (stre_opt == 'VONMISES' → RES='Y')
# alforce:   FAIL (DIFF — generated C++ prints 'N')
#
# See header comments in mod_b.f90 / sub_check.f90 for the root-cause chain.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_check.f90 mod_a.f90 mod_b.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_len_inquiry")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_len_inquiry_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_len_inquiry_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_len_inquiry_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub_check.f90 → C++) ──────
alforce_add_convert(gap_char_len_inquiry sub_check.f90)

# ── 3) C++ executable (driver.f90 + mod_a/mod_b native, sub_check.cpp C++) ─
# mod_a.f90 / mod_b.f90 are compiled into both targets → each writes its own
# .mod, so the module directories MUST differ or ninja reports "multiple rules
# generate".
set(GENERATED_CPP "${GEN_DIR}/sub_check.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_len_inquiry_cpp
    driver.f90 ${GENERATED_CPP} mod_a.f90 mod_b.f90)
set_target_properties(f2c_gap_char_len_inquiry_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_len_inquiry_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_len_inquiry_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_len_inquiry_cpp f2c_gap_char_len_inquiry_convert)
add_dependencies(all_cpp f2c_gap_char_len_inquiry_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_len_inquiry"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_len_inquiry" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_len_inquiry" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
