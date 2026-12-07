# gap_char_len_inquiry_2 — CHARACTER(LEN(<external char var>)) length mapped
# to 1, ALL files converted to C++ (full-project conversion mode).
#
# Every file (mod_a.f90, mod_b.f90, sub_check.f90, driver.f90) is converted —
# exactly the MYSTRAN edd pipeline, which converts all 1961 sources together
# so CC_OUTPUT_DESCRIBERS.f90 / SCONTR.f03 / SOLID_STRESS_OUTPUTS.f90 are all
# converted and the cross-file USE path applies.
#
# Fortran:   PASS (stre_opt == 'VONMISES' → RES='Y')
# alforce:   FAIL (DIFF — generated C++ prints 'N')
#
# See header comments in mod_a.f90 / mod_b.f90 / sub_check.f90 for the
# root-cause chain (ModuleUsePass snapshot vs CharLenResolutionPass order).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_check.f90 mod_a.f90 mod_b.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_len_inquiry_2")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_len_inquiry_2_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_len_inquiry_2_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_len_inquiry_2_${FC_COMPILER})

# ── 2) Convert target (pipeline — ALL files → C++) ─────────────
alforce_add_convert(gap_char_len_inquiry_2 driver.f90 sub_check.f90 mod_a.f90 mod_b.f90)

# ── 3) C++ executable (all .cpp) ───────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/driver.cpp"
    "${GEN_DIR}/sub_check.cpp"
    "${GEN_DIR}/mod_a.cpp"
    "${GEN_DIR}/mod_b.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_len_inquiry_2_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_char_len_inquiry_2_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_char_len_inquiry_2_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_len_inquiry_2_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_len_inquiry_2_cpp f2c_gap_char_len_inquiry_2_convert)
add_dependencies(all_cpp f2c_gap_char_len_inquiry_2_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_len_inquiry_2"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_len_inquiry_2" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_len_inquiry_2" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
