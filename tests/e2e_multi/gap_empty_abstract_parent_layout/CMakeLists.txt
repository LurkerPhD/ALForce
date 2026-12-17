# gap_empty_abstract_parent_layout — a converted unit constructs a derived
# type whose abstract parent has an EMPTY component part, then crosses the
# ABI to native Fortran.  gfortran gives the empty parent 0 bytes; the
# generated C++ struct embeds it as a 1-byte (padded to 8) member, shifting
# every following real(8) component by 8 bytes.  Native Fortran reads the
# shifted fields (s6=0, s8=s6, s9=s8).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS mod_damping.f90 conv_use.f90 driver.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_empty_abstract_parent_layout")

# ── 1) Fortran reference executable (all three files native) ────
add_executable(f2c_gap_empty_abstract_parent_layout_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_empty_abstract_parent_layout_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_empty_abstract_parent_layout_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists conv_use.f90 only ──
alforce_add_convert(gap_empty_abstract_parent_layout
    conv_use.f90 mod_damping.f90 driver.f90)

# ── 3) C++ executable: Fortran driver + native module + generated conv_use.cpp ──
set(GENERATED_CPP "${GEN_DIR}/conv_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_empty_abstract_parent_layout_cpp
    driver.f90 mod_damping.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_empty_abstract_parent_layout_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_empty_abstract_parent_layout_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_empty_abstract_parent_layout_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_empty_abstract_parent_layout_cpp
    f2c_gap_empty_abstract_parent_layout_convert)
add_dependencies(all_cpp f2c_gap_empty_abstract_parent_layout_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_empty_abstract_parent_layout"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_empty_abstract_parent_layout" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_empty_abstract_parent_layout" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
