# gap_module_stub_line_truncation_variant — discriminating variant: the
# over-long stub line is a single long CHARACTER PARAMETER literal with NO
# comma break point.  deepf2c's step6 must split inside the literal (line
# continuation with '&'), not merely wrap array constructors or comma
# lists; any comma-only wrapper leaves this line > 132 cols and the stub
# compile reports "Line truncated" -> no long_str_mod.mod -> consumer
# BUILD_FAIL.
#
# Fortran:   PASS (prints 150 / AAA / AAA, needs -ffree-line-length-none)
# deepf2c:   FAIL before fix (BUILD_FAIL — stub compile truncated)

include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS driver.f90 consumer.f90 mod.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_line_truncation_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
# mod.f90's PARAMETER literal line exceeds 132 columns; the reference must
# compile with a relaxed line length (gfortran: -ffree-line-length-none,
# ifort: -extend-source).
add_executable(f2c_gap_module_stub_line_truncation_variant_${FC_COMPILER} ${FORT_SRCS})
if(FC_COMPILER MATCHES "gfortran")
    set_source_files_properties(mod.f90 PROPERTIES COMPILE_FLAGS "-ffree-line-length-none")
else()
    set_source_files_properties(mod.f90 PROPERTIES COMPILE_FLAGS "-extend-source")
endif()
set_target_properties(f2c_gap_module_stub_line_truncation_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_line_truncation_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only mod.f90 → C++, per f2c_convert.txt) ─
deepf2c_add_convert(gap_module_stub_line_truncation_variant ${FORT_SRCS})

# ── 3) C++ executable (driver.f90 + consumer.f90 native, mod.cpp C++) ─
set(GENERATED_CPP "${GEN_DIR}/mod.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_line_truncation_variant_cpp
    driver.f90 consumer.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_line_truncation_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_line_truncation_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_line_truncation_variant_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_line_truncation_variant_cpp f2c_gap_module_stub_line_truncation_variant_convert)
add_dependencies(all_cpp f2c_gap_module_stub_line_truncation_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_line_truncation_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_line_truncation_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_line_truncation_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
