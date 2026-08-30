# gap_module_stub_implied_do_init_variant — discriminating variant of
# gap_module_stub_implied_do_init: the module-level array initializer uses
# an implied-do array constructor (/('0', I=0,49)/), and the native
# consumer READS the initialized variables (COMM(0), IERRFL(1)) instead of
# only a scalar sibling.
#
# This discriminates the complete fix from partial/proxy fixes:
#   - pre-fix:   stub renders "(//)" → gfortran rejects the stub → no
#                gap_scontr_like_variant.mod → consumer BUILD_FAIL
#   - stub-only: stub compiles but generated C++ module global has no
#                static init (COMM zero-initialized) → value check fails →
#                DIFF
#   - full fix:  stub mirrors (/('0', I=0,49)/) AND C++ COMM[] is
#                statically initialized to '0'/'N' → prints _ok
#
# Fortran:   PASS (prints gap_module_stub_implied_do_init_variant_ok)
# deepf2c:   FAIL pre-fix (BUILD_FAIL), PASS with the complete fix
include(../../cmake/deepf2c_test.cmake)

set(FORT_SRCS main.f90 consumer.f90 scontr_like.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_module_stub_implied_do_init_variant")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_module_stub_implied_do_init_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_module_stub_implied_do_init_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_module_stub_implied_do_init_variant_${FC_COMPILER})

# ── 2) Convert target (pipeline — only scontr_like.f90 → C++) ─
deepf2c_add_convert(gap_module_stub_implied_do_init_variant ${FORT_SRCS})

# ── 3) C++ executable (main.f90 + consumer.f90 native,
#        scontr_like.cpp C++) — consumer.f90 USEs
#        GAP_SCONTR_LIKE_VARIANT, whose .mod comes from the pipeline's
#        stub compilation ─
set(GENERATED_CPP "${GEN_DIR}/scontr_like.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_module_stub_implied_do_init_variant_cpp
    main.f90 consumer.f90 ${GENERATED_CPP})
set_target_properties(f2c_gap_module_stub_implied_do_init_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_cpp"
    LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_module_stub_implied_do_init_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src")
target_link_libraries(f2c_gap_module_stub_implied_do_init_variant_cpp PRIVATE m stdc++)
add_dependencies(f2c_gap_module_stub_implied_do_init_variant_cpp f2c_gap_module_stub_implied_do_init_variant_convert)
add_dependencies(all_cpp f2c_gap_module_stub_implied_do_init_variant_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_module_stub_implied_do_init_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_module_stub_implied_do_init_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_module_stub_implied_do_init_variant" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
