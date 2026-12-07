# gap_misaligned_char_actuals — implicit-interface call with a
# misaligned CHARACTER actual drops hidden length slots
# Sources: benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ELEM_STRAINS.f90
#          (CALL WRITE_ROD with an extra FILL(1:16) actual) +
#          benchmarks/MYSTRAN/Source/LK9/L91/WRITE_ROD.f90 (callee)
# Prod cycle: LK9/L91/WRITE_ELEM_STRAINS  Failure: BUILD_FAIL
#
# Root cause: CALL WRITE_ROD(ISUBCASE, NUM, FILL(1:1), FILL(1:16),
# ITABLE, TITLEI, ...) is an implicit-interface call
# (WRITE_ELEM_STRAINS_USE_IFs has no WRITE_ROD interface).  The extra
# CHARACTER actual FILL(1:16) sits at INTEGER dummy ITABLE's position,
# shifting every later actual by one.  CallABIClassifierPass classifies
# each actual against the callee's dummy declaration by position: the
# misaligned CHARACTER actuals lose their hidden length slots, so the
# generated call passes 6 value args + 2 hidden lengths while the callee
# signature declares 5 value args + 3 hidden lengths — the last value
# arg collides with a f2c_len parameter and the C++ build fails
# (gfortran builds fine: implicit interface, positional passing, no type
# checking).
#
# Targets:
#   f2c_gap_misaligned_char_actuals_fortran — both files as Fortran
#   f2c_gap_misaligned_char_actuals_cpp     — both files -> C++

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f callee.f)

# ---- Read f2c_convert.txt ------------------------------------
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  gap_misaligned_char_actuals: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ---- Generated directory -------------------------------------
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_misaligned_char_actuals")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ---- 1) Fortran executable -----------------------------------
add_executable(f2c_gap_misaligned_char_actuals_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_misaligned_char_actuals_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ---- 2) Convert target ---------------------------------------
alforce_add_convert(gap_misaligned_char_actuals main.f callee.f)

# ---- 3) C++ executable (both files -> C++) -------------------
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_misaligned_char_actuals_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_misaligned_char_actuals_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_misaligned_char_actuals_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_misaligned_char_actuals_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_misaligned_char_actuals_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_misaligned_char_actuals_cpp)

# ---- 4) CTest - compare --------------------------------------
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_misaligned_char_actuals"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_misaligned_char_actuals" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_misaligned_char_actuals" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
