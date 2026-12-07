# gap_intent_in_char_var_arg — INTENT(IN) CHARACTER(1) variable actual
# forwarded to a sibling subroutine is lowered to `const fstring.data()`
# (const char*) against the callee's generated `void*` parameter →
# g++ 'invalid conversion from const void* to void*' build failure.
#
# Sources: benchmarks/MYSTRAN/Source/LK9/L92/CALC_ELEM_STRAINS.f90
#          (caller; CALL ONE_D_STRAIN_OUTPUTS(..., WRITE_OGEL,
#           WRITE_FEMAP) with INTENT(IN) CHARACTER(1) dummies)
#          benchmarks/MYSTRAN/Source/LK9/L92/ONE_D_STRAIN_OUTPUTS.f90
#          (callee; same INTENT(IN) CHARACTER(1) dummies)
# Prod cycle: CALC_ELEM_STRAINS  Failure: BUILD_FAIL
#   CALC_ELEM_STRAINS.cpp:33 'invalid conversion from const void* to
#   void* [-fpermissive]' (write_ogel.data() / write_femap.data())
#
# Fortran:   PASS (prints 'GAP_CALLEE: Y N 10 5', 'GAP OK: NUM1= 1',
#                  'GAP ALL OK'; exit 0)
# alforce:   FAIL (caller.cpp does not compile — same const void* error)
#
# main.f90 / caller.f90 / callee.f90 are all converted (full-project
# conversion mode, exactly the MYSTRAN edd pipeline).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f90 caller.f90 callee.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_intent_in_char_var_arg")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_intent_in_char_var_arg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_intent_in_char_var_arg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_intent_in_char_var_arg_${FC_COMPILER})

# ── 2) Convert target (pipeline — ALL files → C++) ─────────────
alforce_add_convert(gap_intent_in_char_var_arg main.f90 caller.f90 callee.f90)

# ── 3) C++ executable (all .cpp) ───────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/caller.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_intent_in_char_var_arg_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_intent_in_char_var_arg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_intent_in_char_var_arg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_intent_in_char_var_arg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_intent_in_char_var_arg_cpp f2c_gap_intent_in_char_var_arg_convert)
add_dependencies(all_cpp f2c_gap_intent_in_char_var_arg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_intent_in_char_var_arg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_intent_in_char_var_arg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_intent_in_char_var_arg" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
