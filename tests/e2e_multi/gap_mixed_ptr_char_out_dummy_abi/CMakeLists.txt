# gap_mixed_ptr_char_out_dummy_abi — converted C++ caller vs native-Fortran
# callee with a `character(len=:), pointer, intent(out)` dummy argument.
#
# Source: benchmark/028-tblite/tblite/build/_deps/toml-f-src/src/tomlf/ser.f90
#         (calls tomlf_type_keyval::get_string in src/tomlf/type/keyval.f90)
# Prod cycle: build/_deps/toml-f-src/src/tomlf/ser.f90
#             CRASHED tftest and tblite/xtb-param (SIGSEGV in get_string:
#             length pointer _val passed by value 0)
#
# Fortran:   PASS (all 4 configs; prints PASS len=5)
# alforce:   FAIL (native callee SIGSEGV: is_deferred_alloc_char_dummy excludes
#            POINTER, so caller passes fstring_view* and length by value 0)

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 native_mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_mixed_ptr_char_out_dummy_abi")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_mixed_ptr_char_out_dummy_abi_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_mixed_ptr_char_out_dummy_abi_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_mixed_ptr_char_out_dummy_abi_${FC_COMPILER})

# ── 2) Convert target (pipeline — consumer.f90 + native_mod.f90) ──
alforce_add_convert(gap_mixed_ptr_char_out_dummy_abi ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + native_mod.f90 native Fortran, consumer.cpp C++) ──
set(GENERATED_CPP "${GEN_DIR}/consumer.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_mixed_ptr_char_out_dummy_abi_cpp
    driver.f90 ${GENERATED_CPP} native_mod.f90)
set_target_properties(f2c_gap_mixed_ptr_char_out_dummy_abi_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_mixed_ptr_char_out_dummy_abi_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_mixed_ptr_char_out_dummy_abi_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_mixed_ptr_char_out_dummy_abi_cpp f2c_gap_mixed_ptr_char_out_dummy_abi_convert)
add_dependencies(all_cpp f2c_gap_mixed_ptr_char_out_dummy_abi_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_mixed_ptr_char_out_dummy_abi"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_mixed_ptr_char_out_dummy_abi" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_mixed_ptr_char_out_dummy_abi" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
