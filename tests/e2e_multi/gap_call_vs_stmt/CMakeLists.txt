# gap_call_vs_stmt — EXTERNAL WRITE vs Fortran WRITE statement.
# main.f is converted to C++, tools.f stays Fortran.
# alforce generates f2c_integer write_(...) forward decl for EXTERNAL WRITE
# when the return type is unknown (single-file conversion), which conflicts
# with runtime write.h's void write_().

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f tools.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_call_vs_stmt")
add_executable(f2c_gap_call_vs_stmt_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_call_vs_stmt_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (only main.f → C++; tools.f stays Fortran) ──
alforce_add_convert(gap_call_vs_stmt main.f tools.f)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all converted) ─────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/tools.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_call_vs_stmt_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_call_vs_stmt_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
target_include_directories(f2c_gap_call_vs_stmt_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_call_vs_stmt_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
get_property(_TNAME GLOBAL PROPERTY ALFORCE_TARGET_NAME)
if(_TNAME)
    add_dependencies(${_TNAME} f2c_gap_call_vs_stmt_cpp)
endif()
get_property(_FNAME GLOBAL PROPERTY ALFORCE_FCHECK_NAME)
if(_FNAME)
    add_dependencies(${_FNAME} f2c_gap_call_vs_stmt_${FC_COMPILER})
endif()

# ── 4) CTest ─────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_call_vs_stmt"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_call_vs_stmt" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_call_vs_stmt" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_call_vs_stmt;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
