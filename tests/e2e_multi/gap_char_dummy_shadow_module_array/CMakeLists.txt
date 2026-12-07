# gap_char_dummy_shadow_module_array — a CONTAINS-internal CHARACTER dummy
# that shadows a USE-imported external-module ALLOCATABLE CHARACTER array,
# forwarded to an external procedure.
#
# host.f90 is converted to C++; mod.f90 (module + callee) and driver.f90
# stay native Fortran.  The generated host.cpp classifies the actual `title`
# by NAME via external_module_var_is_descriptor (the name resolves to the
# module's ALLOCATABLE CHARACTER descriptor) and emits title.base() on the
# f2c::fstring<128> dummy — fstring has no .base() member → BUILD_FAIL,
# mirroring GP_FORCE_BALANCE_PROC.cpp:304.
#
# alforce:   FAIL (build: 'class f2c::fstring<128>' has no member named 'base')
# Fortran:   PASS (prints CALLEE: HELLO WORLD)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 host.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_char_dummy_shadow_module_array")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_char_dummy_shadow_module_array_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_char_dummy_shadow_module_array_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_char_dummy_shadow_module_array_${FC_COMPILER})

# ── 2) Convert target (pipeline — only host.f90 → C++) ──────────
alforce_add_convert(gap_char_dummy_shadow_module_array host.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, host.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/host.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_char_dummy_shadow_module_array_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_char_dummy_shadow_module_array_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_char_dummy_shadow_module_array_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_char_dummy_shadow_module_array_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_char_dummy_shadow_module_array_cpp f2c_gap_char_dummy_shadow_module_array_convert)
add_dependencies(all_cpp f2c_gap_char_dummy_shadow_module_array_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_char_dummy_shadow_module_array"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_char_dummy_shadow_module_array" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_char_dummy_shadow_module_array" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
