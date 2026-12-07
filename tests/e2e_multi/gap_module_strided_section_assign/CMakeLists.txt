# gap_module_strided_section_assign — USE-imported external-module
# EXPLICIT-SHAPE array as LHS of a STRIDED section assignment.  The section
# write must honour the stride; the unstrided runtime walker would zero the
# whole array (sub.f90 converted; mod.f90 + driver.f90 stay native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_strided_section_assign")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_strided_section_assign_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_strided_section_assign_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_strided_section_assign_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution only,
#        sub.f90 → C++) ───────────────────────────────────────
# mod.f90 is in the convert list ONLY so the symbol collector sees DIRECTOR's
# explicit-shape declaration (mirroring MITC_STUF.f90 feeding the collector
# while staying a native stem in the MYSTRAN mixed build).
alforce_add_convert(gap_module_strided_section_assign mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_strided_section_assign_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_strided_section_assign_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_strided_section_assign_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_strided_section_assign_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_strided_section_assign_cpp f2c_gap_module_strided_section_assign_convert)
add_dependencies(all_cpp f2c_gap_module_strided_section_assign_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_strided_section_assign"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_strided_section_assign" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_strided_section_assign" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
