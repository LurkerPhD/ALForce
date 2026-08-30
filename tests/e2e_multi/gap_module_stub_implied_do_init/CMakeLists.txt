# gap_module_stub_implied_do_init — a MODULE whose module-level array
# initializer uses an implied-do array constructor (e.g. (/('0', I=0,49)/))
# is converted to C++; the generated Fortran module stub renders that
# initializer as an empty array constructor "(//)", which gfortran rejects:
#
#   Error: Empty array constructor at (1) is not allowed
#
# so the stub never compiles and its .mod is never emitted.  A still-Fortran
# consumer that USEs it (dof_like.f90, analogous to MYSTRAN's DOF_TABLES
# consumer Interfaces/*.f90) then fails with:
#
#   Fatal Error: Cannot open module file 'gap_scontr_like.mod'
#                for reading at (1): No such file or directory
#
# Mirrors the MYSTRAN mixed-build break: Modules/DOF_TABLES.f90 is PASS
# (C++) and its stub USEs SCONTR, whose stub has the same "(//)" defect,
# so dof_tables.mod is missing and the still-Fortran
# Interfaces/*.f90 consumers (ALLOCATE_DOF_TABLES_Interface.f90 etc.)
# fail to compile:
#
#   Fatal Error: Cannot open module file 'dof_tables.mod'
#                for reading at (1): No such file or directory
#
# Fortran:   PASS (prints gap_module_stub_implied_do_init_ok)
# deepf2c:   FAIL (BUILD_FAIL — gfortran compiling dof_like.f90 cannot find
#                  gap_scontr_like.mod because the stub failed)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 dof_like.f90 scontr_like.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_implied_do_init")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_stub_implied_do_init_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_stub_implied_do_init_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_implied_do_init_${FC_COMPILER})

# ── 2) Convert target (pipeline — only scontr_like.f90 → C++) ─
deepf2c_add_convert(gap_module_stub_implied_do_init ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + dof_like.f90 native,
#        scontr_like.cpp C++) — dof_like.f90 USEs GAP_SCONTR_LIKE,
#        whose .mod no longer exists (stub failed) → gfortran BUILD_FAIL ─
set(GENERATED_CPP "${GEN_DIR}/scontr_like.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_implied_do_init_cpp
    main.f90 dof_like.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_implied_do_init_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_implied_do_init_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_implied_do_init_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_implied_do_init_cpp f2c_gap_module_stub_implied_do_init_convert)
add_dependencies(all_cpp f2c_gap_module_stub_implied_do_init_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_implied_do_init"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_implied_do_init" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_implied_do_init" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
