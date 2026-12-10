# gap_sequence_assoc_element_actual — an ELEMENT actual passed to an ARRAY
# dummy must be passed by ADDRESS (sequence association, F2018 C.10.5), even
# when both the actual and the dummy are `intent(in)` and nothing is written.
#
# src/passes/_op_plan_arg.py::_actual_is_definable returned False for an
# element (`a(k)`) of a caller-`intent(in)` array, so the call was emitted as
#   f2c::abi_call(sum3, static_cast<f2c_r8>(a(k)), &s)
# The callee's assumed-size dummy then indexed a ONE-ELEMENT temporary: x(2)/
# x(3) read past it -> garbage.  In 025-fftpack the same shape (dsint passing
# wsave(iw1..) to sint1's assumed-size dummies) crashed the whole suite.
#
# The rule: an element actual (actual_rank 0) to an array dummy (dummy_rank
# >= 1) is sequence-associated — pass the address, regardless of intent.  A
# PARAMETER/literal is still never definable.
#
# Fortran: prints `sum=9` then PASS.
# alforce before fix: `sum=-2147483648` (reads past the copied element).

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS sum3.f90 caller.f90 main.f90)

set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_sequence_assoc_element_actual")

# ── 1) Fortran reference executable (all Fortran) ──────────────
add_executable(f2c_gap_sequence_assoc_element_actual_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_sequence_assoc_element_actual_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    Fortran_MODULE_DIRECTORY "${GEN_DIR}/mod_ref")
add_dependencies(all_fortran f2c_gap_sequence_assoc_element_actual_${FC_COMPILER})

# ── 2) Convert target (pipeline — all three files → C++) ───────
alforce_add_convert(gap_sequence_assoc_element_actual sum3.f90 caller.f90 main.f90)

# ── 3) C++ executable (all three converted) ────────────────────
set(GENERATED_CPP
    "${GEN_DIR}/sum3.cpp"
    "${GEN_DIR}/caller.cpp"
    "${GEN_DIR}/main.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_sequence_assoc_element_actual_cpp ${GENERATED_CPP})
set_target_properties(f2c_gap_sequence_assoc_element_actual_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
target_include_directories(f2c_gap_sequence_assoc_element_actual_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_sequence_assoc_element_actual_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(f2c_gap_sequence_assoc_element_actual_cpp f2c_gap_sequence_assoc_element_actual_convert)
add_dependencies(all_cpp f2c_gap_sequence_assoc_element_actual_cpp)

# ── 4) CTest — compare Fortran vs C++ output ───────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_sequence_assoc_element_actual"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_sequence_assoc_element_actual" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_sequence_assoc_element_actual" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
