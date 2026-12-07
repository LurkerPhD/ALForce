# gap_char_array_descriptor_abi — cross-file module ALLOCATABLE CHARACTER array
# passed as a whole-array actual to an assumed-length CHARACTER array dummy.
#
# DRIVER.f90 (caller) + SORTI.f90 (callee) + MOD_STUF.f90 (defining module) are
# all converted — mirroring ELESORT.f90 + SORT_INT3_CHAR2.f90 + MODEL_STUF.f03
# in the MYSTRAN pipeline run.  MOD_STUF.f90 is compiled natively Fortran in
# the C++ executable (same as MODEL_STUF.f03 in the mixed build) so the
# descriptor storage comes from gfortran, while DRIVER.cpp references it via
# the generated MOD_STUF.h extern declaration.
#
# The generated DRIVER.cpp emits
#   F2C_ABI_PROC(sorti)(subr_name.data(), _f2c_cat_1.data(), &nele,
#     esort1.base(), esort2.base(), epnt.base(), etype.data(), eoff.data(),
#     6, 31, 8, 1)
# etype/eoff are f2c::fortran_array<f2c::fstring<N>,1> (descriptor view) —
# fortran_array has no .data() member (its gfortran descriptor starts with a
# `void* data` FIELD) -> "expression cannot be used as a function" BUILD_FAIL,
# mirroring ELESORT.cpp:52.
#
# alforce:   FAIL (build: expression cannot be used as a function)
# Fortran:   PASS (sorts ESORT1..EOFF together, prints GAP_SELFCHECK_PASS)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS DRIVER.f90 SORTI.f90 MOD_STUF.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_array_descriptor_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_array_descriptor_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_array_descriptor_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_array_descriptor_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ───────
# MOD_STUF.f90 is in the convert list so the module variables ETYPE/EOFF enter
# global_symbols as ALLOCATABLE (descriptor) arrays — exactly like MODEL_STUF.f03
# being converted in the full MYSTRAN pipeline run.  The generated MOD_STUF.h
# then declares them extern f2c::fortran_array<f2c::fstring<N>,1> while
# DRIVER.cpp calls .data() on them → BUILD_FAIL.
alforce_add_convert(gap_char_array_descriptor_abi ${FORT_SRCS})

# ── 3) C++ executable (MOD_STUF.f90 native Fortran, DRIVER.cpp + SORTI.cpp C++) ──
# MOD_STUF.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/DRIVER.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_array_descriptor_abi_cpp
    ${GENERATED_CPP} "${GEN_DIR}/SORTI.cpp" MOD_STUF.f90)
set_target_properties(f2c_gap_char_array_descriptor_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_array_descriptor_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_array_descriptor_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_array_descriptor_abi_cpp f2c_gap_char_array_descriptor_abi_convert)
add_dependencies(all_cpp f2c_gap_char_array_descriptor_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_array_descriptor_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_array_descriptor_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_array_descriptor_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
