include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod.F90 main.F90)

# ── 1) Fortran executable ────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_guarded_unavailable_procedure")
add_executable(f2c_gap_guarded_unavailable_procedure_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_guarded_unavailable_procedure_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target (pipeline — both files) ────────────────
alforce_add_convert(gap_guarded_unavailable_procedure mod.F90 main.F90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable (mod.cpp + main.cpp) ───────────────────
set(GENERATED_CPP
    "${GEN_DIR}/mod.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_guarded_unavailable_procedure_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_guarded_unavailable_procedure_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_guarded_unavailable_procedure_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_guarded_unavailable_procedure_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_guarded_unavailable_procedure_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_guarded_unavailable_procedure_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_guarded_unavailable_procedure"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_guarded_unavailable_procedure" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_guarded_unavailable_procedure" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_guarded_unavailable_procedure;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
