# Multi-file DISCRIMINATING VARIANT for
# use_and_external_reaches_the_external_header.
#
# Same three sources and the same two definers as the primary case — one name
# `SISNANX`, two symbols: the TOP-LEVEL `sisnanx_` (sisnanx.f) and module
# `LA_XISNANX`'s CONTAINS subprogram (`__la_xisnanx_MOD_sisnanx`).  The caller
# also USEs the module for its OTHER procedure, `LA_ISNAN`.
#
# THE DISCRIMINATOR: this caller spells EXTERNAL as an ATTRIBUTE
# (`LOGICAL, EXTERNAL :: SISNANX`) rather than as a separate statement
# (`LOGICAL SISNANX` + `EXTERNAL SISNANX`) as the primary case does.  Both
# spellings are the same declaration in the standard and both make gfortran
# bind the call to the top-level `sisnanx_` — so the include selection must
# reach `sisnanx.h` for this unit too.
#
# What this kills: a fix that reads the declaration's STATEMENT SHAPE (a
# `HirDeclaration` whose `var_type == "EXTERNAL"`) instead of the symbol the
# scoped table records for this unit.  The attribute form is not a statement
# of its own — it rides on the type declaration — so such a fix misses it,
# falls back to "the unit USEs the module, so take the module header", and
# reproduces the primary case's failure verbatim
# (`'sisnanx_' was not declared in this scope`).  The authority is the
# unit-scope symbol's `is_external` flag, which BOTH spellings set.
#
# `PCALLER` prints both calls (top-level .FALSE. vs module .TRUE.), so the
# claim is compiled AND run.

set(FORT_SRCS caller.f laxisnanx.f90 sisnanx.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_use_external_attr_and_use_variant")

add_executable(f2c_gap_use_external_attr_and_use_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_use_external_attr_and_use_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_gap_use_external_attr_and_use_variant_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp"
            "${GEN_DIR}/sisnanx.cpp"
            -o "${GEN_DIR}/f2c_gap_use_external_attr_and_use_variant_cpp" -lm
    DEPENDS "${GEN_DIR}/caller.cpp" "${GEN_DIR}/laxisnanx.cpp"
            "${GEN_DIR}/sisnanx.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] gap_use_external_attr_and_use_variant")
add_custom_target(f2c_gap_use_external_attr_and_use_variant_cpp
    DEPENDS "${GEN_DIR}/f2c_gap_use_external_attr_and_use_variant_cpp")

add_dependencies(all_fortran f2c_gap_use_external_attr_and_use_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_use_external_attr_and_use_variant_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(gap_use_external_attr_and_use_variant caller.f laxisnanx.f90 sisnanx.f)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_use_external_attr_and_use_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_use_external_attr_and_use_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_use_external_attr_and_use_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
