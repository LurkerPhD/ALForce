# Multi-file test: generic_interface_name_reaches_its_specific_proc
#
# `use LA_XISNAN, only: LA_ISNAN` + a generic call `la_isnan(scale)` must
# resolve to the module's SPECIFIC procedure and must pull the MODULE's
# header -- while `sisnan.f` defines a same-named TOP-LEVEL function whose
# `sisnan_` is a different symbol.  `keepscale`, a same-named different-typed
# sibling unit in the caller's own file, is the trigger: the flat name-merged
# argument table let its INTEGER `scale` shadow the caller's REAL one, so the
# generic call stopped matching and the raw name `la_isnan` leaked into the
# generated C++ -- the corpus's own compile error.
#
# The driver calls SLASSQ and prints SCALE/SUMSQ, so the leaked name is also
# exercised at run time (as a build failure if it leaks).
#
# Migrated from tests/unit/test_generic_interface_name_resolves.py
# (2026-10-11); the text half lives in
# tests/codegen_check_multi/generic_interface_resolves_to_its_specific_proc.

set(FORT_SRCS la_xisnan.F90 sisnan.f slassq.f90 pdrive.f90)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/generic_interface_name_reaches_its_specific_proc")

add_executable(f2c_generic_interface_name_reaches_its_specific_proc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_generic_interface_name_reaches_its_specific_proc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")

add_custom_command(
    OUTPUT "${GEN_DIR}/f2c_generic_interface_name_reaches_its_specific_proc_cpp"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
    COMMAND ${CMAKE_CXX_COMPILER} -std=c++17 -g -Wno-narrowing -Wno-stringop-overflow
            -I"${GEN_DIR}" -I"${F2C_PROJ_ROOT}/src/alforce"
            "${GEN_DIR}/la_xisnan.cpp" "${GEN_DIR}/sisnan.cpp"
            "${GEN_DIR}/slassq.cpp" "${GEN_DIR}/pdrive.cpp"
            -o "${GEN_DIR}/f2c_generic_interface_name_reaches_its_specific_proc_cpp" -lm
    DEPENDS "${GEN_DIR}/la_xisnan.cpp" "${GEN_DIR}/sisnan.cpp"
            "${GEN_DIR}/slassq.cpp" "${GEN_DIR}/pdrive.cpp" ${F2C_RUNTIME_HDRS}
    COMMENT "[c++] generic_interface_name_reaches_its_specific_proc")
add_custom_target(f2c_generic_interface_name_reaches_its_specific_proc_cpp
    DEPENDS "${GEN_DIR}/f2c_generic_interface_name_reaches_its_specific_proc_cpp")

add_dependencies(all_fortran f2c_generic_interface_name_reaches_its_specific_proc_${FC_COMPILER})
add_dependencies(all_cpp     f2c_generic_interface_name_reaches_its_specific_proc_cpp)

include(../../cmake/alforce_test.cmake)
alforce_add_convert(generic_interface_name_reaches_its_specific_proc la_xisnan.F90 sisnan.f slassq.f90 pdrive.f90)

set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "generic_interface_name_reaches_its_specific_proc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "generic_interface_name_reaches_its_specific_proc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("generic_interface_name_reaches_its_specific_proc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
