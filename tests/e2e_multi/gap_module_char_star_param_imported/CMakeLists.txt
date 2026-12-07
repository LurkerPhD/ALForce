# Multi-file test: gap_module_char_star_param_imported
# A module-scope CHARACTER(LEN=*) PARAMETER defined in one converted file and
# referenced from another converted file (cross-TU USE association).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS params_mod.f90 user.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_char_star_param_imported")

# ── 1) Fortran executable (reference) ────────────────────────
add_executable(f2c_gap_module_char_star_param_imported_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_char_star_param_imported_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline) ─────────────────────────────
alforce_add_convert(gap_module_char_star_param_imported ${FORT_SRCS})

# ── 3) C++ executable ─────────────────────────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/params_mod.cpp"
    "${GEN_DIR}/user.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_char_star_param_imported_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_module_char_star_param_imported_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE CXX
)
target_include_directories(f2c_gap_module_char_star_param_imported_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_module_char_star_param_imported_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_module_char_star_param_imported_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_module_char_star_param_imported_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_char_star_param_imported"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_char_star_param_imported" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_char_star_param_imported" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
