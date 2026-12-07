# Multi-file test: multi_nastran_mock
# Simulates NASTRAN directory structure with nested subdirectories.
# Only src/main.f is converted to C++; mis/ and mds/ files stay Fortran.
# All files share COMMON /mock/ across directory boundaries.

# ── Source files (from nested directories) ─────────────────────
set(FORT_SRCS
    src/main.f
    mis/setup.f
    mds/solver.f
    mds/display.f
)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

# Separate converted vs native (by basename matching)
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

message(STATUS "  multi_nastran_mock: files=${FORT_SRCS}")
message(STATUS "    C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/multi_nastran_mock")

# Project root
get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${PROJ_ROOT}" DIRECTORY)

# ── 1) Fortran executable (all files as Fortran reference) ────
add_executable(f2c_multi_nastran_mock_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_multi_nastran_mock_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)
add_dependencies(all_fortran f2c_multi_nastran_mock_${FC_COMPILER})

# ── 2) C++ executable (mixed: C++ main + native Fortran) ─────
set(GENERATED_CPP "")
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    list(APPEND GENERATED_CPP "${GEN_DIR}/${S_BASE}.cpp")
endforeach()
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

set(HAS_MAIN_CONVERTED FALSE)
foreach(S ${CPP_SRCS})
    get_filename_component(S_BASE "${S}" NAME_WE)
    if("${S_BASE}" STREQUAL "main")
        set(HAS_MAIN_CONVERTED TRUE)
    endif()
endforeach()

add_executable(f2c_multi_nastran_mock_cpp ${GENERATED_CPP} ${NATIVE_SRCS})
if(HAS_MAIN_CONVERTED)
    set_source_files_properties(${NATIVE_SRCS} PROPERTIES COMPILE_FLAGS "-fPIE")
    set_target_properties(f2c_multi_nastran_mock_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    )
else()
    set_target_properties(f2c_multi_nastran_mock_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
        LINKER_LANGUAGE Fortran
    )
endif()
target_include_directories(f2c_multi_nastran_mock_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_multi_nastran_mock_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_multi_nastran_mock_cpp f2c_multi_nastran_mock_convert)
add_dependencies(all_cpp f2c_multi_nastran_mock_cpp)

# ── 3) Convert target (pipeline) ──────────────────────────────
include(../../cmake/alforce_test.cmake)
alforce_add_convert(multi_nastran_mock ${FORT_SRCS})

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "multi_nastran_mock"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "multi_nastran_mock" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("multi_nastran_mock" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")

# ── 5) Manifest discovery test (nested directory scanning) ───
add_test(NAME "multi_nastran_mock_manifest"
    COMMAND ${Python3_EXECUTABLE}
        "${CMAKE_CURRENT_SOURCE_DIR}/test_manifest.py")
set_tests_properties("multi_nastran_mock_manifest" PROPERTIES
    TIMEOUT 60 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
