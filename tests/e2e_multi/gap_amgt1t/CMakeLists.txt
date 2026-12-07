# gap_amgt1t — statement function F1(A) suppresses the F1(3) array
#              declaration in a same-named unit (NASTRAN-95 BUILD_FAIL)
# Sources: benchmarks/NASTRAN-95/source/mis/amgt1t.f (failing unit)
#          benchmarks/NASTRAN-95/source/mis/alg13.f  (statement func F1)
#          benchmarks/NASTRAN-95/source/mis/apdb2a.f (array F1, 3rd unit)
#
# Gap: alg13.f defines the statement function F1(A)=...; StatementFunctionPass
# puts F1 into the project-wide ctx.stmt_func_names.  With -fno-automatic,
# SaveParamPass marks locals is_save through the MERGED flat symbol view;
# when a third unit (apdb2a) also declares F1(3), the merged view resolves
# F1 to apdb2a's symbol, so amgt1t's F1 is not hoisted to file scope and
# stays a function-body local declaration.  LowerToCppIRPass then deletes
# every function-body CppVarDecl whose name is in ctx.stmt_func_names —
# amgt1t's local `f2c::arr<f2c_real> f1(3)` is removed → g++ BUILD_FAIL:
#   error: 'f1' was not declared in this scope; did you mean 's1'?
#
# Targets:
#   f2c_gap_amgt1t_fortran — all files as Fortran
#   f2c_gap_amgt1t_cpp     — alg13+amgt1t+apdb2a → C++, main stays Fortran

include(../../cmake/alforce_test.cmake)

set(FORT_SRCS gap_amgt1t_main.f gap_amgt1t_alg13.f gap_amgt1t_amgt1t.f gap_amgt1t_apdb2a.f)

# ── Read f2c_convert.txt ──────────────────────────────────────
set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
set(CONVERT_FILES "")
if(EXISTS "${CONVERT_LIST}")
    file(STRINGS "${CONVERT_LIST}" CONVERT_FILES REGEX "^[^#].+")
endif()

set(CPP_SRCS "")
set(NATIVE_SRCS "")
foreach(S ${FORT_SRCS})
    get_filename_component(S_NAME "${S}" NAME)
    list(FIND CONVERT_FILES "${S_NAME}" _idx)
    if(_idx GREATER -1)
        list(APPEND CPP_SRCS "${S}")
    else()
        list(APPEND NATIVE_SRCS "${S}")
    endif()
endforeach()

message(STATUS "  gap_amgt1t: C++-converted=${CPP_SRCS}  native-fortran=${NATIVE_SRCS}")

# ── Generated directory ───────────────────────────────────────
set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/gap_amgt1t")
get_filename_component(_TMP "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
get_filename_component(PROJ_ROOT "${_TMP}" DIRECTORY)

# ── 1) Fortran executable ────────────────────────────────────
add_executable(f2c_gap_amgt1t_${FC_COMPILER} ${FORT_SRCS})
set_target_properties(f2c_gap_amgt1t_${FC_COMPILER} PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
)

# ── 2) Convert target ────────────────────────────────────────
alforce_add_convert(gap_amgt1t ${CPP_SRCS})

# ── 3) C++ executable (main.f is Fortran, three .cpp are C++) ──
set(GENERATED_CPP
    "${GEN_DIR}/gap_amgt1t_alg13.cpp"
    "${GEN_DIR}/gap_amgt1t_amgt1t.cpp"
    "${GEN_DIR}/gap_amgt1t_apdb2a.cpp")
set_source_files_properties(${GENERATED_CPP} PROPERTIES GENERATED TRUE)

add_executable(f2c_gap_amgt1t_cpp gap_amgt1t_main.f ${GENERATED_CPP})
set_target_properties(f2c_gap_amgt1t_cpp PROPERTIES
    RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
    LINKER_LANGUAGE Fortran
)
target_include_directories(f2c_gap_amgt1t_cpp PRIVATE
    "${GEN_DIR}" "${F2C_PROJ_ROOT}/src/alforce"
)
target_link_libraries(f2c_gap_amgt1t_cpp PRIVATE m stdc++ ${F2C_BLAS_LINK_FLAGS})

# Wire into parent aggregate targets
add_dependencies(all_fortran f2c_gap_amgt1t_${FC_COMPILER})
add_dependencies(all_cpp     f2c_gap_amgt1t_cpp)

# ── 4) CTest — compare ───────────────────────────────────────
set(_int8_flag "")
if(INT8)
    set(_int8_flag "--int8")
endif()
add_test(NAME "gap_amgt1t"
    COMMAND ${Python3_EXECUTABLE}
        "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
        --name "gap_amgt1t" --fc "${FC_COMPILER}"
        --build-dir "${CMAKE_BINARY_DIR}"
        ${_int8_flag})
set_tests_properties("gap_amgt1t" PROPERTIES
    TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
