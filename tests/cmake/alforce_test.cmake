# alforce — CMake test framework (Ninja-optimized)
#
# Functions:
#   alforce_setup()          — one-time init
#   alforce_add_single(name source)
#   alforce_add_convert(name src1 src2 ...)
#
# Build targets per test:
#   f2c_<name>_<FC>    — Fortran reference executable
#   f2c_<name>_convert — Pipeline (Fortran → C++), creates .cpp + .h
#   f2c_<name>_cpp     — C++ executable (uses add_executable with GENERATED sources)

#
# Dependency chain (Ninja tracks these automatically):
#   .f ──→ convert ──→ .cpp ──→ compile ──→ exe ──→ ctest diff
#   pipeline scripts ──→ convert
#   runtime headers ──→ compile (via g++ -MD depfiles)

cmake_minimum_required(VERSION 3.16)
find_package(Python3 REQUIRED)

macro(alforce_setup)
    option(INT8   "INTEGER is 8 bytes" OFF)
    option(REAL8  "REAL is 8 bytes"    OFF)
    # gfortran -r8 (-fdefault-real-8) promotes DOUBLE PRECISION to a
    # 16-byte binary128 that has no C++ equivalent; GFORTRAN_DP8 pairs it
    # with -fdefault-double-8 so DOUBLE PRECISION stays 8 bytes, matching
    # ifort -r8 and the f2c_r8 = double ABI (src/runtime/common.h).
    option(GFORTRAN_DP8 "gfortran -r8: keep DOUBLE PRECISION at 8 bytes" OFF)
    set(FC_COMPILER "gfortran" CACHE STRING "Fortran compiler short name")

    # ── Python interpreter: prefer pypy3 for speed, fallback to python3 ──
    find_program(F2C_PYTHON3 pypy3)
    if(F2C_PYTHON3)
        set(F2C_PYTHON_EXECUTABLE "${F2C_PYTHON3}" CACHE INTERNAL "Python for pipeline")
        message(STATUS "  alforce: using pypy3 for pipeline")
    else()
        set(F2C_PYTHON_EXECUTABLE "${Python3_EXECUTABLE}" CACHE INTERNAL "Python for pipeline")
        message(STATUS "  alforce: pypy3 not found, using ${Python3_EXECUTABLE}")
    endif()

    # ── Fortran flags ──────────────────────────────────────────
    # Test sources deliberately exercise legacy / out-of-bounds patterns,
    # so the gfortran warnings they trigger are suppressed with -w (ifort
    # already builds with -w).  -Wno-array-bounds does NOT silence gfortran's
    # static "out of bounds" diagnostic at -O3, only -w does.
    #
    # -finit-local-zero is a code-generation flag: the e2e reference build
    # passes it, so the conversion must too (alforce_pipeline_cmd appends
    # it).  Without that pairing the reference would zero each local array
    # while the generated C++ left it uninitialized, and any test that
    # reads before writing would DIFF.  (ifort's -zero covers scalars
    # only — arrays are explicitly unaffected — and C++ already
    # value-initializes scalars, so it needs no conversion counterpart.)
    if(FC_COMPILER MATCHES "gfortran")
        set(FORT_BASE "-std=legacy -fcray-pointer -fallow-argument-mismatch -fallow-invalid-boz -fdec -finit-character=32 -finit-local-zero -fPIE -w")
        set(FORT_MOD_PREFIX "-J")
        if(INT8)
            set(FORT_INT8 " -fdefault-integer-8")
        endif()
        if(REAL8)
            set(FORT_REAL8 " -fdefault-real-8")
            if(GFORTRAN_DP8)
                set(FORT_REAL8 "${FORT_REAL8} -fdefault-double-8")
            endif()
        endif()
    elseif(FC_COMPILER MATCHES "ifort")
        set(FORT_BASE "-zero -fpscomp:general -assume:byterecl -w -fPIE")
        # ifort's module-dir flag is -module; gfortran uses -J.
        set(FORT_MOD_PREFIX "-module")
        if(INT8)
            set(FORT_INT8 " -i8")
        endif()
        if(REAL8)
            set(FORT_REAL8 " -r8")
        endif()
    else()
        set(FORT_BASE "")
        set(FORT_MOD_PREFIX "-J")
    endif()

    # Module output dir
    set(F2C_MODULES_DIR "${CMAKE_BINARY_DIR}/modules" CACHE INTERNAL "" FORCE)
    file(MAKE_DIRECTORY "${F2C_MODULES_DIR}")

    # Build Fortran flags as flat string and store in a dedicated var (not CMAKE_Fortran_FLAGS)
    set(F2C_FORT_FLAGS "${FORT_BASE}${FORT_INT8}${FORT_REAL8}")
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}")
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/include")
        set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
    set(F2C_FORT_FLAGS "${F2C_FORT_FLAGS} -I${F2C_MODULES_DIR}")
    # Note: no -J in global flags — CMake Ninja generator handles -J via
    # Fortran_MODULE_DIRECTORY target property. The -I above lets targets
    # find .mod files from other compilation units.
    # Also set the standard CMake variable for use by add_executable with Fortran sources
    set(CMAKE_Fortran_FLAGS "${F2C_FORT_FLAGS}" CACHE STRING "Fortran compiler flags" FORCE)

    # Project root
    get_filename_component(_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
    set(F2C_PROJ_ROOT "${_ROOT}" CACHE INTERNAL "" FORCE)

# ── BLAS for the runtime's MATMUL ───────────────────────────────────────────
# f2c::matmul dispatches REAL*4/REAL*8/COMPLEX*8/COMPLEX*16 to the CBLAS
# entry points and uses a portable kernel for every other element type.  Only
# a translation unit that actually calls MATMUL has an undefined cblas_*
# reference, so linking the library unconditionally is harmless for the tests
# that do not (the linker drops it).
#
# The library is VENDORED (`3rd/openblas/`, OpenBLAS 0.3.34, BSD-3) rather
# than taken from the system: the generated code's numerics are compared
# against a reference, so the BLAS version is part of the measurement and must
# not drift with the machine.
# rpath is spelled ABSOLUTELY, not as $ORIGIN: a test executable is written
# several directories below the project root, so $ORIGIN would not reach it.
set(F2C_BLAS_DIR "${F2C_PROJ_ROOT}/3rd/openblas/lib")
if(EXISTS "${F2C_BLAS_DIR}/libopenblas.so" AND FC_COMPILER MATCHES "gfortran")
    # Handed to the GENERATED-CODE targets only, never to a reference, and only
    # in a gfortran configuration.
    #
    # (1) Not to a reference.  The reference executable is where the goldens
    #     come from, and OpenBLAS also exports `dgemm_`; were it on that link
    #     line it could displace a corpus's own BLAS.  --as-needed (gfortran's
    #     default) drops an unused library, so that looked harmless — but it is
    #     not universal, and ifort keeps it.  So the BLAS goes on each _cpp
    #     target's own target_link_libraries, including the 205 files that set
    #     LINKER_LANGUAGE Fortran (a CMAKE_CXX_STANDARD_LIBRARIES would miss
    #     those).
    #
    # (2) gfortran configurations only, and this is the load-bearing part.
    #     The vendored OpenBLAS is a gfortran build: its DT_NEEDED lists
    #     `libgfortran.so.5`.  Linking it into an IFORT-linked program puts
    #     Intel's Fortran runtime and GNU's in the same process at once, and
    #     they both own Fortran I/O units.  Measured: the i*_ifort builds of
    #     gap_unit5_fortran_cpp_stream and gap_unformatted_reopen_lost failed
    #     with "End of file" / "severe (104): incorrect POSITION= specifier"
    #     the moment the BLAS joined their link line — while the same tests
    #     passed under gfortran, where --as-needed drops the unused library
    #     before it is ever loaded.
    #
    #     So an ifort build keeps the portable kernel for MATMUL: the same
    #     results, lower throughput, and no second Fortran runtime.  Guarded by
    #     tests/unit/test_no_reference_binary_links_the_blas.py.
    set(F2C_BLAS_LINK "${F2C_BLAS_DIR}/libopenblas.so")
    set(F2C_BLAS_LINK_FLAGS
        "${F2C_BLAS_DIR}/libopenblas.so" "-Wl,-rpath,${F2C_BLAS_DIR}")
    set(F2C_BLAS_DEFS "")
else()
    # No vendored BLAS, or an ifort configuration: every element type takes
    # the portable kernel.  Same results, lower throughput — never a build
    # failure — but ONLY because F2C_NO_BLAS travels with the missing link.
    # The define is what makes the runtime dispatch to its portable kernel
    # instead of emitting a `cblas_dgemm` call nothing would resolve; gating
    # the link without gating the call is precisely the state that produced
    # 10 CPP_BUILD_FAILs per ifort configuration (call_matmul_para,
    # gap_matvec, matmul, matmul_real, matmul_complex, array_intrinsics,
    # gap_matmul_slice_view, gap_matmul_module_array_rhs and the two
    # gap_row_partial_slice_assign cases).
    set(F2C_BLAS_LINK "")
    set(F2C_BLAS_LINK_FLAGS "")
    set(F2C_BLAS_DEFS "F2C_NO_BLAS")
    if(NOT EXISTS "${F2C_BLAS_DIR}/libopenblas.so")
        message(STATUS "alforce: no BLAS at ${F2C_BLAS_DIR}; MATMUL uses the portable kernel")
    else()
        message(STATUS "alforce: ${FC_COMPILER} links no BLAS (it is a gfortran build); MATMUL uses the portable kernel")
    endif()
endif()

# ── The define must reach EVERY generated-code TU, not just the targets ─────
# this file creates.  The e2e_multi tests build their own _cpp targets (they
# call target_link_libraries themselves, which is why ${F2C_BLAS_LINK_FLAGS}
# is spelled in 239 places), so a per-target definition here would cover only
# the tests added through alforce_add_single/_generated and silently miss the
# rest.  That is not hypothetical: it left
# gap_matmul_module_array_rhs_variant building against CBLAS with no library
# to resolve it, i.e. exactly the failure this define exists to prevent.
#
# Directory scope is inherited by subdirectories added after this macro runs,
# and every e2e_multi subdirectory is added after it, so one statement covers
# all of them — including tests that do not exist yet.  Guarded by
# tests/unit/test_no_reference_binary_links_the_blas.py, which reads the
# compile lines rather than trusting this comment.
#
# CXX-scoped: the portable-kernel dispatch is a property of the C++ runtime,
# so the macro belongs on the generated C++ only.  An unqualified
# add_compile_definitions would also spell it on every ifort/gfortran command
# line, where nothing reads it.  Written as a generator expression rather than
# target_compile_definitions because the e2e_multi tests create their own
# targets.
if(F2C_BLAS_DEFS)
    add_compile_definitions($<$<COMPILE_LANGUAGE:CXX>:${F2C_BLAS_DEFS}>)
endif()

    # Aggregate targets
    if(NOT TARGET all_fortran)
        add_custom_target(all_fortran)
    endif()
    if(NOT TARGET all_convert)
        add_custom_target(all_convert)
    endif()
    if(NOT TARGET all_cpp)
        add_custom_target(all_cpp)
    endif()

    # Runtime headers (re-convert when ABI-significant headers change)
    #
    # CONFIGURE_DEPENDS: re-glob at build time, so ADDING or REMOVING a file
    # is seen.  Without it the glob is evaluated once and cached, so a
    # deleted ``src/*.py`` stays in the dependency list forever and ninja
    # stops with "missing and no known rule to make it" on a file that was
    # deleted on purpose — which is the opposite of the re-convert this
    # declaration exists to force.
    file(GLOB_RECURSE F2C_RUNTIME_HDRS CONFIGURE_DEPENDS
        "${F2C_PROJ_ROOT}/src/runtime/*.h")
    set(F2C_RUNTIME_HDRS "${F2C_RUNTIME_HDRS}" CACHE INTERNAL "")

    # Pipeline Python scripts — every src/ .py AND every scripts_v2/ .py (any
    # change must re-run the converter; a partial GLOB here silently masks a
    # fix behind stale generated artifacts).  scripts_v2/ is included because
    # the protocol machinery (build_plan/flat_cmake/private_protocol/...) and
    # the pipeline entry point live there.  CONFIGURE_DEPENDS for the reason
    # above.
    file(GLOB_RECURSE F2C_PIPELINE_DEPS CONFIGURE_DEPENDS
        "${F2C_PROJ_ROOT}/scripts_v2/run_pipeline.py"
        "${F2C_PROJ_ROOT}/scripts_v2/*.py"
        "${F2C_PROJ_ROOT}/src/*.py")
    set(F2C_PIPELINE_DEPS "${F2C_PIPELINE_DEPS}" CACHE INTERNAL "")

    message(STATUS "  alforce setup: root=${F2C_PROJ_ROOT}  fc=${FC_COMPILER}")
endmacro()

# ── UTF-8-safe COMMON-block detection ─────────────────────────────
# CMake's file(STRINGS) splits lines that contain multibyte characters,
# which can promote a "COMMON/" substring inside a Chinese comment into a
# false positive (the fragment becomes a line of its own starting with a
# space, matching the fixed-form COMMON regex).  file(READ) preserves raw
# bytes, so read the whole file, split on newlines, and regex each line.
function(alforce_has_common out_var src)
    set(${out_var} FALSE)
    file(READ "${src}" _content)
    string(REPLACE "\n" ";" _lines "${_content}")
    foreach(_l IN LISTS _lines)
        string(REGEX MATCH "^[^cC*!][^!]*[Cc][Oo][Mm][Mm][Oo][Nn][ \\t]*/" _m "${_l}")
        if(_m)
            set(${out_var} TRUE)
            break()
        endif()
    endforeach()
    set(${out_var} ${${out_var}} PARENT_SCOPE)
endfunction()

function(alforce_pipeline_cmd out_var name source_files gen_dir work_dir)
    set(cmd "${F2C_PYTHON_EXECUTABLE}" "${F2C_PROJ_ROOT}/scripts_v2/run_pipeline.py")
    foreach(f ${source_files})
        list(APPEND cmd "${f}")
    endforeach()
    list(APPEND cmd
        "--work-dir"   "${work_dir}"
        "--output-dir" "${gen_dir}"
        "--force" "--fc" "${FC_COMPILER}")
    if(INT8)
        list(APPEND cmd "--int8")
    endif()
    if(REAL8)
        list(APPEND cmd "--real8")
    endif()
    # Per-test flags declared via marker comments in source:
    #   NEEDS_FNO_AUTOMATIC  → add --fno-automatic to pipeline
    foreach(f ${source_files})
        # A GENERATED fixture does not exist at configure time — it is
        # produced by the build — so it can carry no marker and none is
        # needed: the generator decides its own flags.
        if(NOT EXISTS "${f}")
            continue()
        endif()
        file(STRINGS "${f}" _fno_lines REGEX "NEEDS_FNO_AUTOMATIC")
        if(_fno_lines)
            list(APPEND cmd "--fno-automatic")
            break()
        endif()
    endforeach()
    # -finit-local-zero mirrors the reference Fortran build's flag (see
    # FORT_BASE): an opt-in code-generation flag that decides whether a
    # local array declaration initializes storage.
    if(FC_COMPILER MATCHES "gfortran")
        list(APPEND cmd "--finit-local-zero")
    endif()
    list(APPEND cmd
        "--include-dir" "${F2C_PROJ_ROOT}/tests"
        "--include-dir" "${F2C_PROJ_ROOT}/tests/e2e_single"
        "--include-dir" "${F2C_PROJ_ROOT}/tests/include")
    # Expose the test dir's own include layout to the pipeline, mirroring
    # the -I paths the Fortran compiler receives (alforce_setup adds the
    # source dir and its include/ subdir; per-test targets declare extra
    # dirs such as inc/ via target_include_directories).  Without them a
    # #include of a Fortran-syntax .inc would pass through into the
    # generated C++ and g++ would compile the Fortran code.
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/include")
        list(APPEND cmd "--include-dir" "${CMAKE_CURRENT_SOURCE_DIR}/include")
    endif()
    if(IS_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/inc")
        list(APPEND cmd "--include-dir" "${CMAKE_CURRENT_SOURCE_DIR}/inc")
    endif()
    set(${out_var} "${cmd}" PARENT_SCOPE)
endfunction()

function(alforce_add_single NAME FORT_SRC)
    get_filename_component(FORT_SRC_ABS "${FORT_SRC}" ABSOLUTE)
    get_filename_component(FORT_SRC_NAME "${FORT_SRC}" NAME)

    set(GEN_DIR  "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR "${CMAKE_BINARY_DIR}/work/${NAME}")
    set(CPP_OUT  "${GEN_DIR}/${NAME}.cpp")
    set(HDR_OUT  "${GEN_DIR}/${NAME}.h")
    set(FORT_EXE "${GEN_DIR}/f2c_${NAME}_${FC_COMPILER}")
    set(CPP_EXE  "${GEN_DIR}/f2c_${NAME}_cpp")

    # ── Codegen-check tests: convert + structural CHECK, no executable ──
    # The test source declares CODEGEN_CHECK (e.g. a BLOCK DATA unit that is
    # not runnable on its own).  Correctness is verified by CHECK: comment
    # assertions via tests/cmake/f2c_check.py instead of a run-and-diff.
    file(STRINGS "${FORT_SRC_ABS}" _conv_marker REGEX "CODEGEN_CHECK")
    if(_conv_marker)
        # Check for COMMON blocks → common_blocks.cpp is also generated
        alforce_has_common(HAS_COMMON "${FORT_SRC_ABS}")
        set(CONVERT_OUTPUTS "${CPP_OUT}" "${HDR_OUT}")
        if(HAS_COMMON)
            list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/common_blocks.cpp")
        endif()
        alforce_pipeline_cmd(PCMD "${NAME}" "${FORT_SRC_ABS}" "${GEN_DIR}" "${WORK_DIR}")
        add_custom_command(
            OUTPUT ${CONVERT_OUTPUTS}
            COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
            COMMAND ${CMAKE_COMMAND} -E create_symlink
                "${FORT_SRC_ABS}" "${GEN_DIR}/${FORT_SRC_NAME}"
            COMMAND ${PCMD}
            # gen/ keeps only build targets: drop the pipeline's runtime
            # bundle, the diagnostic reports, and the source symlink.
            COMMAND ${CMAKE_COMMAND} -E remove_directory "${GEN_DIR}/runtime"
            COMMAND ${CMAKE_COMMAND} -E remove -f
                "${GEN_DIR}/${FORT_SRC_NAME}"
                "${GEN_DIR}/f2c_report.json" "${GEN_DIR}/success_manifest.json"
            DEPENDS "${FORT_SRC_ABS}" ${F2C_PIPELINE_DEPS} ${F2C_RUNTIME_HDRS}
            COMMENT "[f2c] ${NAME} (codegen-check)")
        add_custom_target(f2c_${NAME}_convert DEPENDS ${CONVERT_OUTPUTS})
        add_dependencies(all_convert f2c_${NAME}_convert)
        # Config-qualified assertions are filtered by f2c_check.py, so each one
        # runs only in the build it was written for.  Two axes are available:
        #
        #   CHECK[I4] / CHECK[I8]        the integer width — a width-specific
        #                                shape (a 4-byte f2c_l4 alias, a
        #                                REAL < DOUBLE PRECISION overlap) has
        #                                no counterpart in the other build.
        #   CHECK[GFORTRAN] / [IFORT]    the compiler — for the ABI macros the
        #                                converter bakes in from --fc
        #                                (F2C_ABI_IFORT / F2C_ABI_GFORTRAN).
        #                                Without the qualifier those are
        #                                unsayable, since the grammar has no
        #                                "or" and either name is necessarily
        #                                absent in the other compiler's build.
        #
        # They are NOT for a shape that differs merely because of a flag:
        # --finit-local-zero is passed on the gfortran side only (ifort has no
        # array equivalent), and qualifying the braces it produces by compiler
        # pins a flag decision to a compiler name.
        set(_chk_int8_flag "")
        if(INT8)
            set(_chk_int8_flag "--int8")
        endif()
        add_test(NAME "${NAME}"
            COMMAND ${Python3_EXECUTABLE}
                "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_check.py"
                --name "${NAME}" --src "${FORT_SRC_ABS}"
                --build-dir "${CMAKE_BINARY_DIR}"
                --fc "${FC_COMPILER}" ${_chk_int8_flag})
        set_tests_properties("${NAME}" PROPERTIES
            TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
        return()
    endif()

    # Check for COMMON blocks → common_blocks.cpp
    alforce_has_common(HAS_COMMON "${FORT_SRC_ABS}")

    # ── 1. Fortran executable ──────────────────────────────────
    add_executable(f2c_${NAME}_${FC_COMPILER} "${FORT_SRC_ABS}")
    # Per-file Fortran flags declared via marker comments in source:
    #   NEEDS_FNO_AUTOMATIC    → add -fno-automatic to Fortran flags
    #   NEEDS_NO_PREPROCESS    → Fortran_PREPROCESS OFF (Hollerith + continuation)
    #   NEEDS_FIXED_FORMAT     → -ffixed-form / -fixed (.f90 with fixed-format features)
    #   NEEDS_NO_IMPLICIT_SAVE → -fautomatic override (PURE + -fno-automatic incompatible)
    file(STRINGS "${FORT_SRC_ABS}" _f2c_tags REGEX "NEEDS_(FNO_AUTOMATIC|NO_PREPROCESS|FIXED_FORMAT|NO_IMPLICIT_SAVE)")
    foreach(_tag ${_f2c_tags})
        if(_tag MATCHES "FNO_AUTOMATIC")
            if(FC_COMPILER MATCHES "gfortran")
                set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES COMPILE_FLAGS "-fno-automatic")
            else()
                set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES COMPILE_FLAGS "-save")
            endif()
        elseif(_tag MATCHES "NO_PREPROCESS")
            set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES Fortran_PREPROCESS OFF)
        elseif(_tag MATCHES "FIXED_FORMAT")
            if(FC_COMPILER MATCHES "gfortran")
                set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES COMPILE_FLAGS "-ffixed-form")
            else()
                set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES COMPILE_FLAGS "-fixed")
            endif()
        elseif(_tag MATCHES "NO_IMPLICIT_SAVE")
            if(FC_COMPILER MATCHES "gfortran")
                set_source_files_properties("${FORT_SRC_ABS}" PROPERTIES COMPILE_FLAGS "-fautomatic")
            endif()
        endif()
    endforeach()
    set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
        Fortran_MODULE_DIRECTORY "${GEN_DIR}/modules")
    add_dependencies(all_fortran f2c_${NAME}_${FC_COMPILER})

    # Build output list for convert
    set(F2C_CONVERT_OUTPUTS "${CPP_OUT}" "${HDR_OUT}")
    if(HAS_COMMON)
        list(APPEND F2C_CONVERT_OUTPUTS "${GEN_DIR}/common_blocks.cpp")
    endif()

    # ── 2. Convert: pipeline .f → .cpp + .h ────────────────────
    alforce_pipeline_cmd(PCMD "${NAME}" "${FORT_SRC_ABS}" "${GEN_DIR}" "${WORK_DIR}")
    add_custom_command(
        OUTPUT ${F2C_CONVERT_OUTPUTS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        COMMAND ${CMAKE_COMMAND} -E create_symlink
            "${FORT_SRC_ABS}" "${GEN_DIR}/${FORT_SRC_NAME}"
        COMMAND ${PCMD}
        # gen/ keeps only build targets: drop the pipeline's runtime bundle,
        # the diagnostic reports, and the source symlink.
        COMMAND ${CMAKE_COMMAND} -E remove_directory "${GEN_DIR}/runtime"
        COMMAND ${CMAKE_COMMAND} -E remove -f
            "${GEN_DIR}/${FORT_SRC_NAME}"
            "${GEN_DIR}/f2c_report.json" "${GEN_DIR}/success_manifest.json"
        DEPENDS "${FORT_SRC_ABS}" ${F2C_PIPELINE_DEPS} ${F2C_RUNTIME_HDRS}
        COMMENT "[f2c] ${NAME}")
    add_custom_target(f2c_${NAME}_convert DEPENDS ${F2C_CONVERT_OUTPUTS})
    add_dependencies(all_convert f2c_${NAME}_convert)

    # ── 3. C++ executable (uses CMake's native dep tracking) ───
    set(CPP_SOURCES "${CPP_OUT}")
    if(HAS_COMMON)
        list(APPEND CPP_SOURCES "${GEN_DIR}/common_blocks.cpp")
    endif()
    add_executable(f2c_${NAME}_cpp ${CPP_SOURCES})
    set_target_properties(f2c_${NAME}_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
    set_source_files_properties("${CPP_OUT}" PROPERTIES GENERATED TRUE)
    if(HAS_COMMON)
        set_source_files_properties("${GEN_DIR}/common_blocks.cpp" PROPERTIES GENERATED TRUE)
    endif()
    target_include_directories(f2c_${NAME}_cpp PRIVATE
        "${F2C_PROJ_ROOT}/src")
    target_link_libraries(f2c_${NAME}_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
    target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})

    add_dependencies(f2c_${NAME}_cpp f2c_${NAME}_convert)
    add_dependencies(all_cpp f2c_${NAME}_cpp)

    # ── 4. CTest (compares Fortran vs C++ output) ──────────────
    #
    # Each test runs in its OWN working directory.  These tests use short,
    # fixed fixture names (gap_tmp.txt, gap_unf.dat, ...) and several pairs
    # share one; with a shared cwd, two tests running in parallel clobbered
    # each other's file, which surfaced as a spurious output DIFF (measured:
    # the READ-1X test read the sibling variant's record).  Isolation makes
    # a fixture name private to the test that wrote it.
    set(_run_dir "${CMAKE_BINARY_DIR}/run/${NAME}")
    file(MAKE_DIRECTORY "${_run_dir}")
    # Tests that open a pre-staged input (e.g. 'input.txt') read it relative
    # to cwd, so the samples must be present in every test dir too.  Taken from
    # the repo (not CMAKE_CURRENT_SOURCE_DIR) so a probe project that includes
    # this file finds them regardless of where its own source dir is.
    set(_samples "${F2C_PROJ_ROOT}/tests/input_file_sample")
    if(EXISTS "${_samples}")
        file(COPY "${_samples}/" DESTINATION "${_run_dir}")
    endif()
    set(_int8_flag "")
    if(INT8)
        set(_int8_flag "--int8")
    endif()
    add_test(NAME "${NAME}"
        COMMAND ${Python3_EXECUTABLE}
            "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_diff.py"
            --name "${NAME}" --fc "${FC_COMPILER}"
            --build-dir "${CMAKE_BINARY_DIR}"
            ${_int8_flag})
    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT 120
        WORKING_DIRECTORY "${_run_dir}")
endfunction()

function(alforce_add_convert NAME)
    set(GEN_DIR   "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR  "${CMAKE_BINARY_DIR}/work/${NAME}")

    # Read f2c_convert.txt to determine which files to convert
    set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
    if(EXISTS "${CONVERT_LIST}")
        file(STRINGS "${CONVERT_LIST}" CONVERT_NAMES REGEX "^[^#].+")
        set(CONVERT_INPUTS "")
        foreach(f ${ARGN})
            get_filename_component(f_name "${f}" NAME)
            list(FIND CONVERT_NAMES "${f_name}" _idx)
            if(_idx GREATER -1)
                list(APPEND CONVERT_INPUTS "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
            endif()
        endforeach()
    else()
        set(CONVERT_INPUTS "")
        foreach(f ${ARGN})
            list(APPEND CONVERT_INPUTS "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
        endforeach()
    endif()

    if(NOT CONVERT_INPUTS)
        message(STATUS "  [${NAME}] no files to convert — skipping")
        add_custom_target(f2c_${NAME}_convert
            COMMAND ${CMAKE_COMMAND} -E echo "nothing to convert")
        return()
    endif()

    # Compute output files (.cpp + .h for each converted source)
    set(CONVERT_OUTPUTS "")
    foreach(f ${CONVERT_INPUTS})
        get_filename_component(f_base "${f}" NAME_WE)
        list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/${f_base}.cpp")
        list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/${f_base}.h")
    endforeach()

    # Check for COMMON blocks → common_blocks.cpp
    set(HAS_COMMON FALSE)
    foreach(f ${CONVERT_INPUTS})
        alforce_has_common(_c "${f}")
        if(_c)
            set(HAS_COMMON TRUE)
        endif()
    endforeach()
    if(HAS_COMMON)
        list(APPEND CONVERT_OUTPUTS "${GEN_DIR}/common_blocks.cpp")
    endif()

    # Pipeline command
    alforce_pipeline_cmd(PCMD "${NAME}" "${CONVERT_INPUTS}" "${GEN_DIR}" "${WORK_DIR}")

    # Create symlinks for source files
    set(SYMLINK_COMMANDS "")
    foreach(f ${CONVERT_INPUTS})
        get_filename_component(f_name "${f}" NAME)
        list(APPEND SYMLINK_COMMANDS
            COMMAND ${CMAKE_COMMAND} -E create_symlink "${f}" "${GEN_DIR}/${f_name}")
    endforeach()

    # gen/ keeps only build targets: drop the pipeline's runtime bundle, the
    # diagnostic reports, and the source symlinks the convert command made.
    set(CLEANUP_FILES "${GEN_DIR}/f2c_report.json" "${GEN_DIR}/success_manifest.json")
    foreach(f ${CONVERT_INPUTS})
        get_filename_component(f_name "${f}" NAME)
        list(APPEND CLEANUP_FILES "${GEN_DIR}/${f_name}")
    endforeach()

    add_custom_command(
        OUTPUT ${CONVERT_OUTPUTS}
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        ${SYMLINK_COMMANDS}
        COMMAND ${PCMD}
        COMMAND ${CMAKE_COMMAND} -E remove_directory "${GEN_DIR}/runtime"
        COMMAND ${CMAKE_COMMAND} -E remove -f ${CLEANUP_FILES}
        DEPENDS ${CONVERT_INPUTS} ${F2C_PIPELINE_DEPS} ${F2C_RUNTIME_HDRS}
        COMMENT "[f2c] ${NAME}")
    add_custom_target(f2c_${NAME}_convert DEPENDS ${CONVERT_OUTPUTS})
    add_dependencies(all_convert f2c_${NAME}_convert)
endfunction()

# ── Fallback source linker ──────────────────────────────────
function(alforce_add_fallback NAME)
    # Link unconverted Fortran sources into the C++ executable.
    set(GEN_DIR  "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR "${CMAKE_BINARY_DIR}/work/${NAME}")
    get_filename_component(PROJ_ROOT "${CMAKE_CURRENT_SOURCE_DIR}" DIRECTORY)
    get_filename_component(PROJ_ROOT "${PROJ_ROOT}" DIRECTORY)

    # Read f2c_convert.txt — files NOT listed are fallback
    set(CONVERT_LIST "${CMAKE_CURRENT_SOURCE_DIR}/f2c_convert.txt")
    set(FALLBACK_SRCS "")
    if(EXISTS "${CONVERT_LIST}")
        file(STRINGS "${CONVERT_LIST}" CONVERT_NAMES REGEX "^[^#].+")
        foreach(f ${ARGN})
            get_filename_component(f_name "${f}" NAME)
            list(FIND CONVERT_NAMES "${f_name}" _idx)
            if(_idx EQUAL -1)  # NOT in convert list → fallback
                list(APPEND FALLBACK_SRCS "${CMAKE_CURRENT_SOURCE_DIR}/${f}")
            endif()
        endforeach()
    endif()

    if(NOT FALLBACK_SRCS)
        message(STATUS "  [${NAME}] no fallback files")
        return()
    endif()

    # Add fallback Fortran sources to the C++ target
    if(TARGET f2c_${NAME}_cpp)
        target_sources(f2c_${NAME}_cpp PRIVATE ${FALLBACK_SRCS})
        set_source_files_properties(${FALLBACK_SRCS} PROPERTIES COMPILE_FLAGS "-fPIE")
        list(LENGTH FALLBACK_SRCS _fs_count)
        message(STATUS "  [${NAME}] ${_fs_count} fallback Fortran source(s) linked")
    else()
        message(WARNING "  [${NAME}] target f2c_${NAME}_cpp not found")
    endif()
endfunction()
# ─────────────────────────────────────────────────────────────────────
#  alforce_add_generated(NAME GENERATOR CHECKER)
#
#  An e2e test whose fixture is GENERATED, not checked in.
#
#  alforce_add_single takes a source that already exists in the tree.  This
#  one runs a generator during the build to produce the fixture under
#  gen/<NAME>/, then does the same three things (gfortran reference, alforce
#  conversion, C++ build) and judges the result with a checker of its own,
#  because the reference and the candidate are compared by the matrix's rule
#  rather than by f2c_diff.py's.
#
#  Why generate at all: a hand-listed case set is the same shape as the
#  defect it is meant to catch — a combination nobody thought of is silently
#  not covered and the fixture reports green.  A generated matrix is the
#  cross product of declared authorities, so its coverage is a property of
#  those authorities rather than of someone's enumeration.  See
#  tests/e2e_gen/fmtmatrix/gen.py.
#
#  A GENERATED test must also bound its COMPILATION UNIT, and that is the
#  generator's job, not this function's: alforce turns one Fortran PROGRAM
#  into ONE C++ function, and g++'s per-function work is superlinear in the
#  statement count, so thousands of cases in one program body become a
#  multi-gigabyte cc1plus under -O3 — times four configs compiling in
#  parallel.  The format matrix OOMed exactly that way.  It now emits its
#  cases as several SUBROUTINEs (one small C++ function each); a new
#  generated test must do the same, or keep its case count small enough that
#  one function is safe.  Budget the unit, never the coverage.
#
#  Why it is not in tests/unit: the check is an e2e (gfortran + alforce + g++
#  over thousands of cells) and cost 160s of a 4:46 unit run.  The suite has
#  two layers and this belongs to the build layer — the framework decides
#  which targets are stale (runner._cmake_source_fp fingerprints the cmake
#  sources and cmake/*.py, which is exactly what a generator edit changes),
#  and CMake's DEPENDS graph decides what to rebuild.  No third mechanism.
# ─────────────────────────────────────────────────────────────────────
function(alforce_add_generated NAME GENERATOR CHECKER)
    get_filename_component(GEN_SCRIPT "${GENERATOR}" ABSOLUTE)
    get_filename_component(CHECK_SCRIPT "${CHECKER}" ABSOLUTE)

    set(GEN_DIR  "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR "${CMAKE_BINARY_DIR}/work/${NAME}")
    set(FORT_SRC "${GEN_DIR}/${NAME}.f90")
    set(CPP_OUT  "${GEN_DIR}/${NAME}.cpp")
    set(HDR_OUT  "${GEN_DIR}/${NAME}.h")
    set(FORT_EXE "${GEN_DIR}/f2c_${NAME}_${FC_COMPILER}")
    set(CPP_EXE  "${GEN_DIR}/f2c_${NAME}_cpp")

    # ── 0. Generate the fixture ────────────────────────────────
    add_custom_command(
        OUTPUT "${FORT_SRC}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}"
        COMMAND "${F2C_PYTHON_EXECUTABLE}" "${GEN_SCRIPT}" -o "${FORT_SRC}"
        DEPENDS "${GEN_SCRIPT}"
        COMMENT "[gen] ${NAME}"
        VERBATIM)
    add_custom_target(f2c_${NAME}_gen DEPENDS "${FORT_SRC}")

    # ── 1. Fortran reference executable ────────────────────────
    add_executable(f2c_${NAME}_${FC_COMPILER} "${FORT_SRC}")
    set_source_files_properties("${FORT_SRC}" PROPERTIES GENERATED TRUE)
    set_target_properties(f2c_${NAME}_${FC_COMPILER} PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}"
        Fortran_MODULE_DIRECTORY "${GEN_DIR}/modules")
    add_dependencies(f2c_${NAME}_${FC_COMPILER} f2c_${NAME}_gen)
    add_dependencies(all_fortran f2c_${NAME}_${FC_COMPILER})

    # ── 2. Convert: .f90 -> .cpp + .h ──────────────────────────
    alforce_pipeline_cmd(PCMD "${NAME}" "${FORT_SRC}" "${GEN_DIR}" "${WORK_DIR}")
    add_custom_command(
        OUTPUT "${CPP_OUT}" "${HDR_OUT}"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        COMMAND ${CMAKE_COMMAND} -E create_symlink
            "${FORT_SRC}" "${GEN_DIR}/${NAME}.f90.gen"
        COMMAND ${PCMD}
        COMMAND ${CMAKE_COMMAND} -E remove_directory "${GEN_DIR}/runtime"
        COMMAND ${CMAKE_COMMAND} -E remove -f
            "${GEN_DIR}/${NAME}.f90.gen"
            "${GEN_DIR}/f2c_report.json" "${GEN_DIR}/success_manifest.json"
        DEPENDS "${FORT_SRC}" ${F2C_PIPELINE_DEPS} ${F2C_RUNTIME_HDRS}
        COMMENT "[f2c] ${NAME}"
        VERBATIM)
    add_custom_target(f2c_${NAME}_convert DEPENDS "${CPP_OUT}" "${HDR_OUT}")
    add_dependencies(f2c_${NAME}_convert f2c_${NAME}_gen)
    add_dependencies(all_convert f2c_${NAME}_convert)

    # ── 3. C++ executable ──────────────────────────────────────
    add_executable(f2c_${NAME}_cpp "${CPP_OUT}")
    set_source_files_properties("${CPP_OUT}" PROPERTIES GENERATED TRUE)
    set_target_properties(f2c_${NAME}_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
    # Compile the matrix UNOPTIMIZED, and this is the only place the decision
    # can live: a generated test is judged cell-by-cell against gfortran by its
    # own check.py (nothing about it measures speed), while its translation unit
    # is the biggest in the suite by construction — fmtmatrix multiplies its two
    # authorities into 20120 cases and cc1plus goes past 2 GB on the 2.3 MB unit
    # this produces, times the configs building at once.  Optimizing it buys
    # nothing and costs both memory and wall clock, measured on that unit:
    #
    #     -O0  2.60 GB   37 s
    #     -O2  2.97 GB  381 s
    #     -O3  3.57 GB  254 s
    #
    # Putting this in `alforce_add_single` instead does NOT work: this function
    # creates its own targets and never calls it, so a guard there is dead code
    # that reads as correct.  (It was, until tests/unit/
    # test_generated_e2e_compiles_unoptimized.py started asking CMake for the
    # command instead of reading this file.)  Ordinary e2e tests keep their -O3
    # via the configure, which is the control that test also pins.
    target_compile_options(f2c_${NAME}_cpp PRIVATE -O0)
    target_include_directories(f2c_${NAME}_cpp PRIVATE "${F2C_PROJ_ROOT}/src")
    target_link_libraries(f2c_${NAME}_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
    target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})

    add_dependencies(f2c_${NAME}_cpp f2c_${NAME}_convert)
    add_dependencies(all_cpp f2c_${NAME}_cpp)

    # ── 4. Judge: gfortran output vs generated output ──────────
    add_test(NAME "${NAME}"
        COMMAND "${F2C_PYTHON_EXECUTABLE}" "${CHECK_SCRIPT}"
            --src "${FORT_SRC}"
            --ref-exe "${FORT_EXE}"
            --cpp-exe "${CPP_EXE}"
            --fc "${FC_COMPILER}")
    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT 900
        WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
    message(STATUS "  + generated e2e: ${NAME}")
endfunction()

# ═════════════════════════════════════════════════════════════════════════
#  alforce_add_runtime(NAME SRC)
#
#  A test of the C++ RUNTIME HEADERS THEMSELVES (src/runtime/*.h).
#
#  Why it is its own kind.  The three e2e kinds all start from a .f source:
#  they convert it, build the generated C++, and diff against a Fortran
#  reference.  A runtime probe has no Fortran, no conversion and no
#  reference — it includes a header, exercises it, and asserts.  So it cannot
#  be an e2e test; but it IS compiled and RUN, so it cannot be a pytest test
#  either.  Hence: compiled here, judged by ctest, discovered by the file
#  being in tests/runtime/.
#
#  The probe's EXIT STATUS is the verdict — no recorded output and no
#  comparison step.  It asserts with the macros in tests/runtime/check.h and
#  returns rt_check::done().  (Not <cassert>: this suite builds with
#  optimisation on, assert() compiles away under NDEBUG, and a check that
#  vanishes reports PASS.)
#
#  Like e2e_single/e2e_gen, registration is by the file existing: drop a
#  tests/runtime/<name>.cpp and it becomes a ctest named <name>.  There is no
#  list to keep in sync (see the call site in tests/CMakeLists.txt).
# ═════════════════════════════════════════════════════════════════════════
function(alforce_add_runtime NAME SRC)
    set(GEN_DIR "${CMAKE_BINARY_DIR}/gen/${NAME}")

    add_executable(f2c_${NAME}_cpp "${SRC}")
    set_target_properties(f2c_${NAME}_cpp PROPERTIES
        RUNTIME_OUTPUT_DIRECTORY "${GEN_DIR}")
    target_include_directories(f2c_${NAME}_cpp PRIVATE "${F2C_PROJ_ROOT}/src")
    target_link_libraries(f2c_${NAME}_cpp PRIVATE m ${F2C_BLAS_LINK_FLAGS})
    target_compile_definitions(f2c_${NAME}_cpp PRIVATE ${F2C_BLAS_DEFS})
    add_dependencies(all_cpp f2c_${NAME}_cpp)

    # ctest runs the probe and reads its exit status.  Quoted with
    # "$<TARGET_FILE:...>" rather than a hand-built path so the executable's
    # name and location stay CMake's business.
    add_test(NAME "${NAME}" COMMAND "$<TARGET_FILE:f2c_${NAME}_cpp>")
    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT 120
        WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()


# ── Multi-file codegen-check tests ──────────────────────────────────────
#
# A codegen check whose subject is the INTERACTION between two or more
# sources: two same-named units, two same-named COMMON blocks, a module and
# its user.  Merging them into one file would destroy the subject, so the
# sources stay apart and the assertions are collected from all of them
# (f2c_check.py --src takes a list) and matched against every translation
# unit the conversion produced (--multi).
#
# Registered from a directory, the convention e2e_multi uses and the same
# one scripts_v2/edd/runner.py scans: tests/codegen_check_multi/<name>/ with
# an f2c_check.txt listing the sources in the order the pipeline should see
# them.  A directory with no f2c_check.txt carries no assertions and is
# skipped rather than registered as a vacuous test.
#
# The test name is the directory name, not a source file's: there is no
# single stem to name it after.
function(alforce_add_multifile_check NAME SRC_DIR)
    set(CHECK_LIST "${SRC_DIR}/f2c_check.txt")
    if(NOT EXISTS "${CHECK_LIST}")
        message(STATUS "  [multi-check] ${NAME}: no f2c_check.txt — skipping")
        return()
    endif()

    # Only bare path characters are accepted, so a comment line (or any prose)
    # can never contribute a source.  A looser "^[^#].+" let a '**' inside a
    # comment through as a path, and ninja then reported a missing dependency.
    file(STRINGS "${CHECK_LIST}" REL_SRCS REGEX "^[A-Za-z0-9_./-]+$")
    if(NOT REL_SRCS)
        message(STATUS "  [multi-check] ${NAME}: f2c_check.txt lists no sources — skipping")
        return()
    endif()

    set(SRCS "")
    foreach(R ${REL_SRCS})
        string(STRIP "${R}" R)
        list(APPEND SRCS "${SRC_DIR}/${R}")
    endforeach()

    set(GEN_DIR  "${CMAKE_BINARY_DIR}/gen/${NAME}")
    set(WORK_DIR "${CMAKE_BINARY_DIR}/work/${NAME}")

    # One command line runs the pipeline over all sources, preserving the
    # relative layout (measured: passing a file list produces the same
    # subdirectory structure as passing the directory).
    alforce_pipeline_cmd(PCMD "${NAME}" "${SRCS}" "${GEN_DIR}" "${WORK_DIR}")
    add_custom_command(
        OUTPUT "${GEN_DIR}/.done"
        COMMAND ${CMAKE_COMMAND} -E make_directory "${GEN_DIR}" "${WORK_DIR}"
        COMMAND ${PCMD}
        COMMAND ${CMAKE_COMMAND} -E touch "${GEN_DIR}/.done"
        DEPENDS ${SRCS} ${F2C_PIPELINE_DEPS} ${F2C_RUNTIME_HDRS}
        COMMENT "[f2c] ${NAME} (multi-file codegen-check)")
    add_custom_target(f2c_${NAME}_convert DEPENDS "${GEN_DIR}/.done")
    add_dependencies(all_convert f2c_${NAME}_convert)

    # Build the argument list explicitly: --src repeats once per source, so a
    # path containing a space cannot be split into two arguments.
    set(_chk_args "${F2C_PROJ_ROOT}/scripts_v2/util/f2c_check.py"
                  --name "${NAME}" --multi)
    foreach(S ${SRCS})
        list(APPEND _chk_args --src "${S}")
    endforeach()
    list(APPEND _chk_args --build-dir "${CMAKE_BINARY_DIR}"
                         --fc "${FC_COMPILER}")
    if(INT8)
        list(APPEND _chk_args --int8)
    endif()
    add_test(NAME "${NAME}" COMMAND ${Python3_EXECUTABLE} ${_chk_args})
    set_tests_properties("${NAME}" PROPERTIES
        TIMEOUT 120 WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")
endfunction()
