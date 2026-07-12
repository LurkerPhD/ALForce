# gap_wh_gigtkg — EXTERNAL WRITE conflicts with runtime write_
# Extracted from NASTRAN-95/mis/gigtkg.f
# Both .f files are converted to C++; the key is that write_ must not
# conflict with the runtime's f2c::write (IoStatement path).

include(../cmake/deepf2c_test.cmake)

set(FORT_SRCS gap_wh_gigtkg.f impl.f)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_wh_gigtkg")
add_executable(f2c_gap_wh_gigtkg_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_wh_gigtkg_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (all files to C++) ─────────────────────
deepf2c_add_convert(gap_wh_gigtkg ${FORT_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (all converted) ─────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/gap_wh_gigtkg.cpp"
    "${GEN_DIR}/impl.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_wh_gigtkg_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_wh_gigtkg_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
target_include_directories(f2c_gap_wh_gigtkg_cpp PRIVATE
    "${GEN_DIR}" "${PROJ_ROOT}/src"
)
target_link_libraries(f2c_gap_wh_gigtkg_cpp PRIVATE m stdc++)

# Wire into parent aggregate targets
get_property(_TNAME GLOBAL PROPERTY DEEPF2C_TARGET_NAME)
if(_TNAME)
    add_dependencies(${_TNAME} f2c_gap_wh_gigtkg_cpp)
endif()
get_property(_FNAME GLOBAL PROPERTY DEEPF2C_FCHECK_NAME)
if(_FNAME)
    add_dependencies(${_FNAME} f2c_gap_wh_gigtkg_${FC_COMPILER})
endif()

# ── 4) CTest ─────────────────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_wh_gigtkg"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/tests/cmake/f2c_diff.py"
        --name "gap_wh_gigtkg" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_wh_gigtkg" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_wh_gigtkg;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
