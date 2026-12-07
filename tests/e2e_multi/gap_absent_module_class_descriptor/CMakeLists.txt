# gap_absent_module_class_descriptor — a type-bound call on a type whose
# declaring module is NOT in the conversion set crosses the native class
# descriptor ABI; the same call on a CONVERTED module must not.
#
# Source: benchmarks/016-json-fortran/json-fortran/test/jf_test_15.F90
#         + src/json_value_module.F90 / src/json_file_module.F90
#
# Fortran: compiles and runs on all 4 configs (native_n = 4, conv_n = 10,
# cdv PASS).  alforce: both converted units build, the mixed build links
# against the native module, and the two calls agree with the reference.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS dtm_driver.f90 dtm_use.f90 dtm_conv.f90 dtm_native.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_absent_module_class_descriptor")

# ── 1) Fortran reference executable (all four files native) ────
add_executable(f2c_gap_absent_module_class_descriptor_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_absent_module_class_descriptor_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref"
)
add_dependencies(all_fortran f2c_gap_absent_module_class_descriptor_${FC_COMPILER})

# ── 2) Convert target — f2c_convert.txt lists dtm_use.f90 + dtm_conv.f90 ──
# dtm_native.f90 is passed so the helper can see it, but it is not listed in
# f2c_convert.txt and therefore stays Fortran (the layering rule).
alforce_add_convert(gap_absent_module_class_descriptor
    dtm_use.f90 dtm_conv.f90 dtm_native.f90 dtm_driver.f90)

# ── 3) C++ executable: Fortran driver + native module + generated .cpp ──
# dtm_native.f90 is compiled into BOTH targets, so each needs its own module
# directory or ninja reports "multiple rules generate .../dtm_native.mod".
set(GENERATED_CPP "${GEN_DIR}/dtm_use.cpp" "${GEN_DIR}/dtm_conv.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_absent_module_class_descriptor_cpp
    dtm_driver.f90 dtm_native.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_absent_module_class_descriptor_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_absent_module_class_descriptor_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_absent_module_class_descriptor_cpp PRIVATE
    m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_absent_module_class_descriptor_cpp
    f2c_gap_absent_module_class_descriptor_convert)
add_dependencies(all_cpp f2c_gap_absent_module_class_descriptor_cpp)

# ── 4) CTest — compare Fortran vs C++ output ─────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_absent_module_class_descriptor"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_absent_module_class_descriptor" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_absent_module_class_descriptor" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
