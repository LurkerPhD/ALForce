# gap_dsmsg — INCLUDE'd PARAMETER constants are inlined into array
# dimensions but NOT substituted in DO-loop bounds, so the generated
# subs.cpp references undeclared identifiers (maxfcb / maxpri).
# Extracted from benchmarks/NASTRAN-95/source/mds/dsmsg.f + DSIOF.COM.
# Prod cycle: baseline (dschk)  Failure: BUILD_FAIL
#   dsmsg.cpp:380:22: error: 'maxfcb' was not declared in this scope
#   dsmsg.cpp:398:22: error: 'maxpri' was not declared in this scope
# Same pattern fails in ~6 units of the PASS set (dsgnwr, dsmsg, dsnmdd,
# geturn, gnfiat, qopen).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f subs.f subs2.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_dsmsg")
add_executable(f2c_gap_dsmsg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_dsmsg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — subs.f with INCLUDE 'DSIOF.COM') ─
alforce_add_convert(gap_dsmsg subs.f subs2.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (driver.f is Fortran entry, subs.cpp is C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/subs.cpp"
    "${GEN_DIR}/subs2.cpp")
# Check for COMMON blocks → common_blocks.cpp
set(HAS_COMMON FALSE)
file(STRINGS "${CMAKE_CURRENT_SOURCE_DIR}/subs.f" COMMON_LINES REGEX
 "^[^cC*!].*[Cc][Oo][Mm][Mm][Oo][Nn][ \t]+/")
if(COMMON_LINES)
    set(HAS_COMMON TRUE)
endif()
if(HAS_COMMON)
    list(APPEND GENERATED_CPP "${GEN_DIR}/common_blocks.cpp")
endif()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

# Fortran driver + C++ converted code: mixed build
add_executable(f2c_gap_dsmsg_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_dsmsg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_dsmsg_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_dsmsg_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_dsmsg_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_dsmsg_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_dsmsg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_dsmsg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_dsmsg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_dsmsg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
