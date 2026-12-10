# gap_derived_deferred_char_component_layout — a derived type whose FIRST
# component is a deferred-length ALLOCATABLE CHARACTER and whose SECOND
# component is a scalar INTEGER.
#
# gfortran stores such a component as an inline DATA pointer with the LENGTH
# hoisted to a hidden trailing field at the end of the record, so the
# following integer lands at offset 8.  alforce's generated C++ struct emits
# f2c::fortran_char = {len@0, data@8} inline, pushing the integer to offset
# 16.  sizeof agrees (24) but the integer offset does not (8 vs 16).
#
# In the mixed build the module and main stay native Fortran; only the
# setter is converted.  The converted setter writes ID at C++ offset 16
# (gfortran's hidden character-length slot), the native reader still reads 7
# at offset 8 -> DIFF.  In the production fftpack run the same mismatch made
# main.cpp call testsuite_type%collect out of the wrong slot (0x5 = len of
# "check") -> SEGFAULT on every ctest case.
#
# Fortran:   PASS (id=42)
# alforce:   FAIL (id=7 — write lost in the length slot)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_dt_char_mod.f90 gap_dt_char_setter.f90 gap_dt_char_main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_derived_deferred_char_component_layout")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_derived_deferred_char_component_layout_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_derived_deferred_char_component_layout_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_derived_deferred_char_component_layout_${FC_COMPILER})

# ── 2) Convert target (pipeline — all 3 files) ─────────────────
alforce_add_convert(gap_derived_deferred_char_component_layout ${FORT_SRCS})

# ── 3) C++ executable (module + main native, setter.cpp C++) ───
#    Only gap_dt_char_setter.f90 is linked as C++, so its ID write touches
#    the gfortran-owned derived-type record at the C++ field offset.
set(GENERATED_CPP "${GEN_DIR}/gap_dt_char_setter.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_derived_deferred_char_component_layout_cpp
    ${GENERATED_CPP} gap_dt_char_mod.f90 gap_dt_char_main.f90)
set_target_properties(f2c_gap_derived_deferred_char_component_layout_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_derived_deferred_char_component_layout_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_derived_deferred_char_component_layout_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_derived_deferred_char_component_layout_cpp f2c_gap_derived_deferred_char_component_layout_convert)
add_dependencies(all_cpp f2c_gap_derived_deferred_char_component_layout_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_derived_deferred_char_component_layout"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_derived_deferred_char_component_layout" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_derived_deferred_char_component_layout" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
