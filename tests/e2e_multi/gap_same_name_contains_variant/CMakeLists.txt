# gap_same_name_contains_variant — discriminating variant of
# gap_same_name_contains.
#
# The parent case has one same-named CONTAINS child (INNER1) under two hosts
# and child-local variable names that differ (X1/LL).  A proxy fix that
# resolves host association by NAME — either by keeping the name-keyed
# child→host record and "trying every host registered under the name", or by
# falling back to whichever host scope is found first — still passes the
# parent case, because it only has to find SOME scope declaring the name.
#
# Here both hosts declare the SAME name (X) with DIFFERENT TYPES — INTEGER 5
# in HOST1, REAL 5.0 in HOST2 — and the child writes ``MAX(X, X)``, whose
# LOWERING the host's type selects: an INTEGER X emits ``f2c::max_int(x, x)``
# (prints 5) and a REAL X emits ``f2c::max_real(x, x)`` (prints 5.00000000).
# So the host's identity is visible in the OUTPUT, not just in the C++
# identifier (which is ``x`` either way, since the child captures by ``[&]``).
#
# A name-keyed / scope-order-dependent resolution types BOTH children from the
# last host registered, so HOST1's child prints 5.00000000 instead of 5 and the
# diff rejects it.  Only an identity-keyed host record ((file_id, unit) — a
# name is not an identity across files) reproduces the reference output.
#
# All three files are converted so each host's .cpp carries its own child
# lambda and its own host variable.

include(../../cmake/alforce_test.cmake)
set(FORT_SRCS main.f host1.f host2.f)
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_same_name_contains_variant")
add_executable(f2c_gap_same_name_contains_variant_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_same_name_contains_variant_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
alforce_add_convert(gap_same_name_contains_variant host1.f host2.f)
set(GENERATED_CPP "${GEN_DIR}/host1.cpp" "${GEN_DIR}/host2.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)
add_executable(f2c_gap_same_name_contains_variant_cpp main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_same_name_contains_variant_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}" LINKER_LANGUAGE Fortran)
target_include_directories(f2c_gap_same_name_contains_variant_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce")
target_link_libraries(f2c_gap_same_name_contains_variant_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})
add_dependencies(all_fortran f2c_gap_same_name_contains_variant_${FC_COMPILER})
add_dependencies(all_cpp f2c_gap_same_name_contains_variant_cpp)
add_test(NAME "gap_same_name_contains_variant"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_same_name_contains_variant" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}" ${_int8_flag})
set_tests_properties("gap_same_name_contains_variant" PROPERTIES
    ENVIRONMENT "CTEST_NAME=gap_same_name_contains_variant;F2C_BINARY_DIR=${CMAKE_BINARY_DIR}")
