# gap_module_array_col_section — USE-imported external-module EXPLICIT-SHAPE
# 2D array as LHS of a column-section assignment.  alforce lowers
# DIRECTOR(:,GP) = MIDSURFACE_NORMAL(:,GP) to `director.col(gp) = ...`, but
# the module array header is a bare C array (f2c_r8[3*melgp]) which has no
# `.col()` member → BUILD_FAIL, mirroring MITC_INITIALIZE.cpp:93's compile
# error (sub.f90 converted; mod.f90 + driver.f90 stay native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_array_col_section")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_array_col_section_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_array_col_section_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_array_col_section_${FC_COMPILER})

# ── 2) Convert target (pipeline — mod.f90 for type resolution only,
#        sub.f90 → C++) ───────────────────────────────────────
# mod.f90 is in the convert list ONLY so the symbol collector sees DIRECTOR's
# explicit-shape declaration (mirroring MITC_STUF.f90 feeding the collector
# while staying a native stem in the MYSTRAN mixed build).
alforce_add_convert(gap_module_array_col_section mod.f90 sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_array_col_section_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_module_array_col_section_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_array_col_section_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_array_col_section_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_array_col_section_cpp f2c_gap_module_array_col_section_convert)
add_dependencies(all_cpp f2c_gap_module_array_col_section_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_array_col_section"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_array_col_section" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_array_col_section" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
