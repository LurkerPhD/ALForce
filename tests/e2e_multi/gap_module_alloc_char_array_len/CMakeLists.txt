# gap_module_alloc_char_array_len — LEN() over an ALLOCATABLE CHARACTER array
# imported from an external (native) module.
#
# sub_check.f90 is converted to C++; mod_a.f90 (the module declaring CROW)
# and driver.f90 stay native Fortran — exactly the
# ALLOCATE_TEMPLATE.f90 / STF_TEMPLATE_ARRAYS.f90 split in the MYSTRAN
# mixed build.
#
# Fortran:   PASS (LEN(crow)==1 → driver prints 'LEN_OK')
# alforce:   FAIL (BUILD_FAIL — f2c::len has no fortran_array<fstring<1>,1>
#           overload; see header comments in sub_check.f90)
#
# See header comments in sub_check.f90 / mod_a.f90 for the root-cause chain.

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 sub_check.f90 mod_a.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_alloc_char_array_len")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_alloc_char_array_len_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_alloc_char_array_len_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_alloc_char_array_len_${FC_COMPILER})

# ── 2) Convert target (pipeline — only sub_check.f90 → C++) ──────
alforce_add_convert(gap_module_alloc_char_array_len sub_check.f90)

# ── 3) C++ executable (driver.f90 + mod_a native, sub_check.cpp C++) ─
# mod_a.f90 is compiled into both targets → each writes its own .mod, so the
# module directories MUST differ or ninja reports "multiple rules generate".
set(GENERATED_CPP "${GEN_DIR}/sub_check.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_alloc_char_array_len_cpp
    driver.f90 ${GENERATED_CPP} mod_a.f90)
set_target_properties(f2c_gap_module_alloc_char_array_len_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_alloc_char_array_len_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_module_alloc_char_array_len_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_module_alloc_char_array_len_cpp f2c_gap_module_alloc_char_array_len_convert)
add_dependencies(all_cpp f2c_gap_module_alloc_char_array_len_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_alloc_char_array_len"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_alloc_char_array_len" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_alloc_char_array_len" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
