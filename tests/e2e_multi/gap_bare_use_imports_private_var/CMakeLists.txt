# gap_bare_use_imports_private_var — a bare `use` of an external (unconverted)
# module whose PRIVATE member `i` is wrongly imported by alforce, shadowing
# the subroutine's own local loop variable `i` (mirrors EIG_LANCZOS_ARPACK:
# `F2C_ABI_MODULE(iount1, i)` = 0 → ERROR 9777, NCV=0 instead of 28).
#
# sub.f90 is converted to C++; mod.f90 (defines PRIVATE i) and driver.f90
# stay native Fortran.  The generated sub.cpp emits the loop body as
# `ncv = f2c::imul(F2C_ABI_MODULE(m_iount, i), nev)` — the native module's
# PRIVATE i is 0 → prints NCV= 0 instead of NCV= 28.
#
# alforce:   FAIL (DIFF — NCV= 0 vs NCV= 28)
# Fortran:   PASS (prints NCV= 28)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_bare_use_imports_private_var")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_bare_use_imports_private_var_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_bare_use_imports_private_var_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_bare_use_imports_private_var_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_bare_use_imports_private_var sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_bare_use_imports_private_var_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_bare_use_imports_private_var_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_bare_use_imports_private_var_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_bare_use_imports_private_var_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_bare_use_imports_private_var_cpp f2c_gap_bare_use_imports_private_var_convert)
add_dependencies(all_cpp f2c_gap_bare_use_imports_private_var_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_bare_use_imports_private_var"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_bare_use_imports_private_var" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_bare_use_imports_private_var" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
