# gap_intent_in_forward_extproc — INTENT(IN) dummy forwarded from a CONTAINS
# internal subprogram to an external procedure in another source file.
# Source: benchmarks/MYSTRAN/Source/UTIL/PARAM_CORDS_ACT_CORDS.f90
#   CALL SHP2DQ ( ..., IORD, ... ) from GET_QUAD_COORDS (CONTAINS internal).
#   build_mystran/bisect_logs/068.log: PARAM_CORDS_ACT_CORDS.cpp:38 —
#   invalid conversion from 'const void*' to 'void*' (argument &iord to
#   shp2dq_, whose declaration header EMG7/SHP2DQ.h is #included).
#
# caller.f90 + callee.f90 → C++ (callee.h mirrors SHP2DQ.h);
# driver.f stays Fortran.  Generated caller.cpp emits
# F2C_ABI_PROC(calc)(&n, ...) inside the lambda with n a `const T&`
# (host INTENT(IN) dummy) → const void* into void* → BUILD_FAIL.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f caller.f90 callee.f90)

# ── Read f2c_convert.txt ──────────────────────────────────────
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

message(STATUS "  gap_intent_in_forward_extproc: C++=${CPP_SRCS}  native=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_intent_in_forward_extproc")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_intent_in_forward_extproc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_intent_in_forward_extproc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_intent_in_forward_extproc caller.f90 callee.f90)

# ── 3) C++ executable (driver.f native; caller.cpp + callee.cpp C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/caller.cpp"
    "${GEN_DIR}/callee.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_intent_in_forward_extproc_cpp driver.f ${GENERATED_CPP})
set_target_properties(f2c_gap_intent_in_forward_extproc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_intent_in_forward_extproc_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_intent_in_forward_extproc_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_intent_in_forward_extproc_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_intent_in_forward_extproc_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_intent_in_forward_extproc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_intent_in_forward_extproc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_intent_in_forward_extproc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
