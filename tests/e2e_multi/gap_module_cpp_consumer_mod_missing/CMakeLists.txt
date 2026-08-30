# gap_module_cpp_consumer_mod_missing — a MODULE converted to C++ no longer
# emits its Fortran .mod file, so a still-Fortran consumer (an Interface
# module that USEs the aggregator module) fails to compile:
#
#   use_ifs_mod.f90      MODULE GAP_ELAS_USE_IFs       — converted to C++
#   interface_mod.f90    MODULE GAP_ELAS_Interface     — stays Fortran, USEs it
#   main.f90             PROGRAM                       — USEs the Interface
#
# Mirrors the MYSTRAN mixed-build break: USE_IFs/SHELL_ABD_MATRICES_USE_IFs.f90
# is PASS (C++), while Interfaces/SHELL_ABD_MATRICES_Interface.f90 is still
# Fortran and compiles with:
#
#   Fatal Error: Cannot open module file 'shell_abd_matrices_use_ifs.mod'
#                for reading at (1): No such file or directory
#
# Fortran:   PASS (prints gap_module_cpp_consumer_mod_missing_ok)
# deepf2c:   FAIL (BUILD_FAIL — gfortran compiling interface_mod.f90 cannot
#                  find gap_elas_use_ifs.mod because use_ifs_mod.f90 was
#                  converted to C++ and no longer emits it)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 interface_mod.f90 use_ifs_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_cpp_consumer_mod_missing")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_cpp_consumer_mod_missing_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_cpp_consumer_mod_missing_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_cpp_consumer_mod_missing_${FC_COMPILER})

# ── 2) Convert target (pipeline — only use_ifs_mod.f90 → C++) ─
deepf2c_add_convert(gap_module_cpp_consumer_mod_missing ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + interface_mod.f90 native,
#        use_ifs_mod.cpp C++) — interface_mod.f90 USEs GAP_ELAS_USE_IFs,
#        whose .mod no longer exists → gfortran BUILD_FAIL ─
set(GENERATED_CPP "${GEN_DIR}/use_ifs_mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_cpp_consumer_mod_missing_cpp
    main.f90 interface_mod.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_cpp_consumer_mod_missing_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_cpp_consumer_mod_missing_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_cpp_consumer_mod_missing_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_cpp_consumer_mod_missing_cpp f2c_gap_module_cpp_consumer_mod_missing_convert)
add_dependencies(all_cpp f2c_gap_module_cpp_consumer_mod_missing_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_cpp_consumer_mod_missing"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_cpp_consumer_mod_missing" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_cpp_consumer_mod_missing" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
