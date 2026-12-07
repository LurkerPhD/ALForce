# gap_generic_binding_absent_module_type_variant — USE'd module declaring the
# type is not in the conversion set, and the type is reached through a GENERIC
# type-bound binding whose specifics differ in ARITY AND DUMMY FORM.
# Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_17.F90
#
# alforce: FAIL before the fix — the convert target produces no vga_use.cpp
#   (error[H008]: unit 'VGA_USE' contains an untyped expression
#   (HirMemberAccess)), so the C++ executable has no such translation unit.
# gfortran: OK (driver + consumer + module, all native Fortran).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS vga_driver.f90 vga_use.f90 include/vga_mod.f90)

# ── 1) Fortran executable (all three files native) ────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_generic_binding_absent_module_type_variant")
add_executable(f2c_gap_generic_binding_absent_module_type_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_generic_binding_absent_module_type_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)

# ── 2) Convert target — f2c_convert.txt lists ONLY vga_use.f90 ──
# include/vga_mod.f90 is NOT passed to the helper (and not listed in
# f2c_convert.txt), so it is not a pipeline input.  The helper adds
# <dir>/include to the pipeline's --include-dir, so the declaring module
# stays *visible* while being absent from the conversion set
# (scripts_v2/edd/dependency.py::producer_ready).
alforce_add_convert(gap_generic_binding_absent_module_type_variant vga_use.f90)

get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 3) C++ executable: Fortran driver + Fortran module + generated .cpp ──
# include/vga_mod.f90 is compiled into BOTH targets, so each needs its own
# module directory or ninja reports "multiple rules generate .../vga_mod.mod".
set(GENERATED_CPP "${GEN_DIR}/vga_use.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_generic_binding_absent_module_type_variant_cpp
    vga_driver.f90 include/vga_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_generic_binding_absent_module_type_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_generic_binding_absent_module_type_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_generic_binding_absent_module_type_variant_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})

add_dependencies(all_fortran f2c_gap_generic_binding_absent_module_type_variant_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_generic_binding_absent_module_type_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_generic_binding_absent_module_type_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_generic_binding_absent_module_type_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_generic_binding_absent_module_type_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_generic_binding_absent_module_type_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}"
)
