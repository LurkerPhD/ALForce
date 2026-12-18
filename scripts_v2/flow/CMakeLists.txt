# ═════════════════════════════════════════════════════════════════════════
# ALForce test flow — the top level of the CMake-native flow.
#
# This file only REGISTERS tests: it globs each kind and hands every test to
# the module that owns the decisions (scripts_v2/flow/flow_cmake.cmake,
# which is also what tests/cmake/alforce_test.cmake includes for a standalone
# project).  Keeping the decisions in one included module is what makes the
# flow and a standalone project the same engine rather than two copies.
# ═════════════════════════════════════════════════════════════════════════
cmake_minimum_required(VERSION 3.16)
project(alforce_tests LANGUAGES C CXX Fortran)

include(${CMAKE_CURRENT_LIST_DIR}/flow_cmake.cmake)

# ── generated e2e: tests/e2e_gen/<name>/ (gen.py + check.py) ─────────────
# Registered FIRST so Ninja schedules long serial generators (fmtmatrix) at t=0
# instead of at the tail of the build when other cores are idle.
file(GLOB GEN_SCRIPTS CONFIGURE_DEPENDS ${TESTS}/e2e_gen/*/gen.py)
foreach(g ${GEN_SCRIPTS})
    get_filename_component(d "${g}" DIRECTORY)
    get_filename_component(n "${d}" NAME)
    if(NOT EXISTS "${d}/check.py")
        continue()
    endif()
    flow_wanted(${n} W)
    if(W)
        flow_add_gen(${n} "${g}")
    endif()
endforeach()

# e2e_single
file(GLOB SINGLE CONFIGURE_DEPENDS
     ${TESTS}/e2e_single/*.f ${TESTS}/e2e_single/*.f90
     ${TESTS}/e2e_single/*.F ${TESTS}/e2e_single/*.F90
     ${TESTS}/e2e_single/*.for ${TESTS}/e2e_single/*.f77)
foreach(s ${SINGLE})
    get_filename_component(n "${s}" NAME_WE)
    flow_wanted(${n} W)
    if(W)
        flow_add_e2e(${n} "" "${s}")
    endif()
endforeach()

# codegen_check
file(GLOB CHECKS CONFIGURE_DEPENDS
     ${TESTS}/codegen_check/*.f ${TESTS}/codegen_check/*.f90
     ${TESTS}/codegen_check/*.F ${TESTS}/codegen_check/*.F90
     ${TESTS}/codegen_check/*.for ${TESTS}/codegen_check/*.f77)
foreach(s ${CHECKS})
    get_filename_component(n "${s}" NAME_WE)
    flow_wanted(${n} W)
    if(W)
        flow_add_codegen_check(${n} "${s}")
    endif()
endforeach()

# runtime probes
file(GLOB PROBES CONFIGURE_DEPENDS ${TESTS}/runtime/*.cpp)
foreach(s ${PROBES})
    get_filename_component(n "${s}" NAME_WE)
    flow_wanted(${n} W)
    if(W)
        flow_add_runtime(${n} "${s}")
    endif()
endforeach()

# ── multi-file codegen checks: tests/codegen_check_multi/<name>/ ─────────
# One pipeline run over all the sources (their relative layout is the
# subject), judged by f2c_check.py --multi.  Same shape as the single-file
# check, so it produces its verdict artifact the same way.
file(GLOB MULTI_CHECKS CONFIGURE_DEPENDS LIST_DIRECTORIES true
     ${TESTS}/codegen_check_multi/*)
foreach(d ${MULTI_CHECKS})
    if(NOT IS_DIRECTORY "${d}" OR NOT EXISTS "${d}/f2c_check.txt")
        continue()
    endif()
    get_filename_component(n "${d}" NAME)
    flow_wanted(${n} W)
    if(NOT W)
        continue()
    endif()
    # Only bare path characters — a comment line must never contribute a
    # source (a loose pattern let a '**' in prose through as a path).
    file(STRINGS "${d}/f2c_check.txt" REL REGEX "^[A-Za-z0-9_./-]+$")
    if(NOT REL)
        continue()
    endif()
    set(_srcs "")
    foreach(r ${REL})
        string(STRIP "${r}" r)
        list(APPEND _srcs "${d}/${r}")
    endforeach()
    set(G ${GEN}/${n})
    flow_convert_marker(${n} CONVERT_OUT "${_srcs}")
    set(_cargs "")
    foreach(s ${_srcs})
        list(APPEND _cargs --src "${s}")
    endforeach()
    add_custom_command(
        OUTPUT ${G}/verdict.txt
        COMMAND ${Python3_EXECUTABLE} ${HELPERS}/make_verdict.py
                ${G}/verdict.txt 120 --
                ${Python3_EXECUTABLE} ${PROJ}/scripts_v2/util/f2c_check.py
                --name "${n}" --multi ${_cargs}
                --build-dir "${CMAKE_BINARY_DIR}" --fc "${FC_SHORT}"
                ${INT8_ARGS}
        # Same reason as the single-file check (flow_cmake.cmake): the
        # ``CHECK:`` lines f2c_check.py evaluates live in the SOURCES, so an
        # edit to an assertion alone must re-run the verdict.  Depending on
        # the converted output by itself silently kept the old verdict — an
        # unchanged source re-converts to identical bytes, so the convert
        # edge never touches its ``.done`` stamp.  Measured: verdict 14:57
        # still FAIL while the generated slassq.cpp already carried the
        # asserted spelling, and deleting the verdict made it PASS.
        DEPENDS ${CONVERT_OUT} ${_srcs}
                "${PROJ}/scripts_v2/util/f2c_check.py"
        COMMENT "[check] ${n}")
    add_custom_target(f2c_${n}_verdict ALL DEPENDS ${G}/verdict.txt)
    add_test(NAME "${n}"
             COMMAND ${Python3_EXECUTABLE} ${HELPERS}/assert_verdict.py
                     ${G}/verdict.txt)
    set_tests_properties("${n}" PROPERTIES TIMEOUT 120
                         WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endforeach()

# Unit (pytest) tests are NOT registered here on purpose: a unit verdict is a
# statement about src/ right now, so it is judged by running pytest in-process
# in edd.runner.run_all — never as a build target, which a warm Ninja graph
# would prune into a held-over verdict.  See tests/unit/CMakeLists? (none) and
# the "unit tests are never cached" rule.

# e2e_multi — each dir has its own CMakeLists which include(../../cmake/
# alforce_test.cmake) and call its alforce_add_convert API.  That file
# includes the same flow_cmake.cmake module this top level does, so the dirs
# are registered unchanged and run on the same engine.
file(WRITE "${CMAKE_BINARY_DIR}/f2c_not_applicable.txt" "")
option(FLOW_MULTI "register e2e_multi" ON)
if(FLOW_MULTI)
# each dir has its own CMakeLists (add_subdirectory keeps them
# working unchanged; they never carried the fingerprint machinery).
file(GLOB MULTI_DIRS CONFIGURE_DEPENDS LIST_DIRECTORIES true ${TESTS}/e2e_multi/*)
foreach(d ${MULTI_DIRS})
    if(IS_DIRECTORY "${d}" AND EXISTS "${d}/CMakeLists.txt")
        get_filename_component(n "${d}" NAME)
        flow_wanted(${n} W)
        if(W)
            add_subdirectory("${d}" "cmake/${n}")
        endif()
    endif()
endforeach()


endif()
