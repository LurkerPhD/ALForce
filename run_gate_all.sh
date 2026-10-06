#!/bin/sh
# Run the ALForce all-C++ gate for all three corpora SEQUENTIALLY — never
# concurrently: two gates at once fabricate DIFFs (they share the machine and
# the timing-sensitive benchmarks).
#
# Each must exit 0.  The verdict's authority is the corpus's own table:
#   014 LAPACK     ctest over its own suite; the driver table's
#                  numerr/otherr per section (LAPACK + BLAS) is the judge
#   012 NASTRAN-95 132 verification decks, golden comparison
#   013 MYSTRAN    488 validation decks, own runner
set -u
cd /home/lurker/deepf2c || exit 2

for c in lapack nastran95 mystran; do
    echo "########## $c gate ##########"
    python3 scripts_v2/edd_loop.py allcpp --mode release -c "f2c_$c.json"
    echo "${c}_GATE_EXIT=$?"
done
