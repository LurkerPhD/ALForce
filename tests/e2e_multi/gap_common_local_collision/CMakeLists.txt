# Multi-file test: gap_common_local_collision
# A unit's LOCAL variable that shares a name with another file's
# /BLANK/ member must stay local — not be bound into the merged
# COMMON storage.  main.f converts to C++; helper.f stays native.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS main.f helper.f)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_common_local_collision")

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_common_local_collision_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_common_local_collision_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_common_local_collision ${FORT_SRCS})

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (main converted, helper native Fortran) ─
set(GENERATED_CPP
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_common_local_collision_cpp ${GENERATED_CPP} helper.f)
set_target_properties(f2c_gap_common_local_collision_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_common_local_collision_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_common_local_collision_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_common_local_collision_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_common_local_collision_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_common_local_collision"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_common_local_collision" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_common_local_collision" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
