# gap_generic_interface_module_proc — a NAMED generic interface over a module
# procedure.  consumer.f90 is converted to C++; gm_m.f90 (which DEFINES the
# specific procedure) and driver.f90 stay native Fortran — the mixed build the
# MYSTRAN decks use.
#
# Fortran:   PASS (driver prints PASS)
# deepf2c:   FAIL (the generated C++ calls `gen(...)`, a symbol that does not
#            exist — the generic name is emitted verbatim instead of being
#            resolved to the specific procedure's module-mangled symbol)
#
# See the header comments in consumer.f90 / gm_m.f90.

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 gm_m.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_generic_interface_module_proc")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_generic_interface_module_proc_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_generic_interface_module_proc_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_generic_interface_module_proc_${FC_COMPILER})

# ── 2) Convert target (pipeline — only consumer.f90 → C++) ──────
deepf2c_add_convert(gap_generic_interface_module_proc ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + gm_m.f90 native, consumer.cpp C++) ─
# gm_m is compiled into both targets → each writes its own .mod, so the module
# directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_generic_interface_module_proc_cpp
    driver.f90 ${GENERATED_CPP} gm_m.f90)
set_target_properties(f2c_gap_generic_interface_module_proc_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_generic_interface_module_proc_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_generic_interface_module_proc_cpp PRIVATE m stdc++)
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
