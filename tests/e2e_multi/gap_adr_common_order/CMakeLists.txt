# gap_adr_common_order — F2C_COMMON binding member order
# Source: benchmarks/NASTRAN-95/source/mis/adr.f (COMMON /BLANK/ BOV,MACH,APP)
# Prod cycle: mis/adr  Failure: BUILD_FAIL
# Root cause: build_common_bindings() orders F2C_COMMON members by the current
# unit's scope INSERTION order (INTEGER APP / REAL MACH precede the COMMON
# statement) instead of the COMMON statement's own member order.  The sequential
# offset binder then binds APP at offset 0 and BOV at offset 8 — this unit reads
# BOV from memory the writer unit (COMMON-order binding) never wrote.

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f sysw.f sysr.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_adr_common_order")
add_executable(f2c_gap_adr_common_order_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_adr_common_order_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files) ─────────────────
deepf2c_add_convert(gap_adr_common_order sysw.f sysr.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main.f is Fortran, sysw.cpp+sysr.cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/sysw.cpp"
    "${GEN_DIR}/sysr.cpp")
set(HAS_COMMON TRUE)
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_adr_common_order_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_adr_common_order_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_adr_common_order_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_adr_common_order_cpp PRIVATE m stdc++)

add_dependencies(all_fortran f2c_gap_adr_common_order_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_adr_common_order_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_adr_common_order"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts/f2c_diff.py"
        --name "gap_adr_common_order" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_adr_common_order" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_adr_common_order;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
