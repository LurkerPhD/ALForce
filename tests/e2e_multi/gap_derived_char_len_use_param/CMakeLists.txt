# gap_derived_char_len_use_param — a derived-type member whose CHARACTER
# length is a USE-imported PARAMETER (JCARD_LEN from SCONTR), read/written
# across the C++/Fortran module boundary.
#
# mod.f90 (MODEL_STUF.f03 analogue) defines
#   TYPE EIG_PARAMS_TYPE
#      CHARACTER(LEN=JCARD_LEN) :: METHOD, NORM, LAP_MAT_TYPE
#      ...
# sub.f90 (BD_EIGRL.f90 analogue) writes eig_params(1)%method='LANCZOS';
# driver.f90 (LINK4.f90 analogue) reads it back natively and prints it.
#
# alforce cannot resolve the USE-imported length symbol inside a derived-
# type member, so the generated struct collapses the members to
# f2c::fstring<1>.  The C++ writer then stores 'L' at offset 0 while the
# native-Fortran reader expects CHARACTER(LEN=16) at offset 0 and sees
# 'L' + 'M'(ASS) + 'D'(PB) + 'Y' — the first bytes of the next members.
#
# alforce:   FAIL (mixed-build DIFF: native reader prints 'LMDY...' instead
#            of 'LANCZOS', matching *ERROR 4005 METHOD IS = LMDY)
# Fortran:   PASS (prints LANCZOS)
#
# Source: benchmarks/MYSTRAN/Source/LK1/L1A-BD/BD_EIGRL.f90
#   EIG_METH = 'LANCZOS'
#   EIG_PARAMS(I_SUB)%METHOD = EIG_METH
# Prod cycle: L1A-BD/BD_EIGRL  Failure: DIFF
#   103_one_subcase.bdf: 21 diffs, LINK4 *ERROR 4005 METHOD IS = LMDY

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90 scontr_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_char_len_use_param")

# ── 1) Fortran reference executable (all native Fortran) ─────────
add_executable(f2c_gap_derived_char_len_use_param_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_char_len_use_param_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_char_len_use_param_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 + sub.f90 → C++) ────────
# mod.f90 is converted so its generated mod.h (with the mis-sized
# fstring<1> members) is what sub.cpp compiles against; the actual module
# symbol comes from the natively compiled mod.f90 below — the exact
# MODEL_STUF split in the MYSTRAN mixed build.
alforce_add_convert(gap_derived_char_len_use_param mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 + scontr_mod.f90 native,
#        sub.cpp C++) ─────────────────────────────────────────────
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_char_len_use_param_cpp
    driver.f90 ${GENERATED_CPP} mod.f90 scontr_mod.f90)
set_target_properties(f2c_gap_derived_char_len_use_param_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_char_len_use_param_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_char_len_use_param_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_char_len_use_param_cpp f2c_gap_derived_char_len_use_param_convert)
add_dependencies(all_cpp f2c_gap_derived_char_len_use_param_cpp)

# ── 4) CTest — compare Fortran vs C++ output ────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_char_len_use_param"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_char_len_use_param" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_char_len_use_param" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
