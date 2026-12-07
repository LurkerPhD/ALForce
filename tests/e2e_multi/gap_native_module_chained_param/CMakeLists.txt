# gap_native_module_chained_param — a native module PARAMETER defined in terms
# of ANOTHER PARAMETER in the same module (base = 2; total = base * 21;
# half = total / 2).
#
# sub.f90 is converted to C++; mod.f90 (the native module) and driver.f90 stay
# native Fortran.  A named constant is inlined at every use site — Fortran emits
# no link symbol for one — so TOTAL must fold to 42 and HALF to 21.  Folding a
# chained definition needs the module's own earlier constants as a value table
# in declaration order; without it the constant has no initializer, the
# consumer treats it as an ordinary module variable, and the generated sub.cpp
# refers to the mangled F2C_ABI_MODULE(gap_chain_mod, total) symbol that does
# not exist → BUILD_FAIL.
#
# Mirrors LAPACK's la_constants (seps = sulp * 0.5_sp, dsafmax = done/ssafmin),
# which stays native in the ARPACK deck.
#
# Fortran:   PASS (TOTAL=42 HALF=21)
# alforce:   FAIL (build: '__gap_chain_mod_MOD_total' was not declared)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_native_module_chained_param")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_native_module_chained_param_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_native_module_chained_param_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_native_module_chained_param_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub.f90 → C++) ──────────
alforce_add_convert(gap_native_module_chained_param sub.f90)

# ── 3) C++ executable (driver.f90 + mod.f90 native, sub.cpp C++) ─
# mod.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_native_module_chained_param_cpp
    driver.f90 ${GENERATED_CPP} mod.f90)
set_target_properties(f2c_gap_native_module_chained_param_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_native_module_chained_param_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_native_module_chained_param_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_native_module_chained_param_cpp f2c_gap_native_module_chained_param_convert)
add_dependencies(all_cpp f2c_gap_native_module_chained_param_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_native_module_chained_param"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_native_module_chained_param" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_native_module_chained_param" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
