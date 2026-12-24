# gap_desc_state_addressing — mixed-language test covering native Fortran
# descriptor state and byte-stride addressing: unallocated, allocated empty,
# zero-width character, non-1 lower bounds, negative-stride pointer write-back,
# rank-reduced 1D pointer write-back, gfortran zero-span pack() result, and
# reallocation across the Fortran/C++ boundary.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_desc_state_addressing")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_desc_state_addressing_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_desc_state_addressing_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_desc_state_addressing_${FC_COMPILER})

# ── 2) Convert target (pipeline — only driver.f90 → C++) ───────
alforce_add_convert(gap_desc_state_addressing driver.f90)

# ── 3) C++ executable (mod.f90 native, driver.cpp C++) ─────────
set(GENERATED_CPP "${GEN_DIR}/driver.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_desc_state_addressing_cpp
    ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_desc_state_addressing_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_desc_state_addressing_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_desc_state_addressing_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_desc_state_addressing_cpp f2c_gap_desc_state_addressing_convert)
add_dependencies(all_cpp f2c_gap_desc_state_addressing_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_desc_state_addressing"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_desc_state_addressing" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_desc_state_addressing" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
