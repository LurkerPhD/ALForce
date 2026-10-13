# alforce — the standalone CMake test framework, one implementation deep.
#
# An e2e_multi directory (and the CMake probe in scripts_v2/tests) includes
# this file directly and calls the alforce_* API.  The API, the per-config
# flags, the content-aware conversion and the verdict artifacts all live in
# scripts_v2/flow/flow_cmake.cmake — the SAME module the flow's own top
# level includes — so a standalone project and `test.py run` cannot drift:
# there is one implementation, not a copy per entry point.
include("${CMAKE_CURRENT_LIST_DIR}/../../scripts_v2/flow/flow_cmake.cmake")
