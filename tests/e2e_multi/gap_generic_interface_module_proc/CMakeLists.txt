# gap_generic_interface_module_proc — a call through a NAMED generic interface
# to its specific MODULE PROCEDURE, in an expression that is not the whole
# right-hand side (`k = gen(j) + 1`).
#
# consumer.f90 and gm_m.f90 are converted to C++; driver.f90 stays native
# Fortran and calls the converted consumer.
#
# Baseline: FAIL — the generic name is emitted verbatim at the call site:
#   consumer.cpp:18:9: error: 'gen' was not declared in this scope
#
# See the header comments in gm_m.f90 / consumer.f90.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 gm_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_generic_interface_module_proc")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_generic_interface_module_proc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_generic_interface_module_proc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_generic_interface_module_proc_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + gm_m.f90 → C++) ─
alforce_add_convert(gap_generic_interface_module_proc ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 native, consumer.cpp + gm_m.cpp C++) ─
# gm_m is compiled into both targets → each writes its own .mod, so the module
# directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp" "${GEN_DIR}/gm_m.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_generic_interface_module_proc_cpp
    driver.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_generic_interface_module_proc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_generic_interface_module_proc_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_generic_interface_module_proc_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_generic_interface_module_proc_cpp f2c_gap_generic_interface_module_proc_convert)
add_dependencies(all_cpp f2c_gap_generic_interface_module_proc_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_generic_interface_module_proc"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_generic_interface_module_proc" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_generic_interface_module_proc" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
