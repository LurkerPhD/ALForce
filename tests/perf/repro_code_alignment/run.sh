#!/bin/bash
# Minimal reproduction: a hot function's speed depends on its own ADDRESS.
#
# Builds the same object code at several link addresses and times it.  The
# only variable is where dhry_ lands; main() is checked to be constant, and
# the padding is linked immediately before dhry.o so nothing else moves.
#
#   ./run.sh            # reproduce the effect
#   ./run.sh --fixed    # same, with -falign-functions=64 (effect gone)
#   ./run.sh --perf     # add the counter evidence (frontend stalls)
#
# Expected (AMD Zen 4, gcc 13, -O2), seconds per call on 2000x2000: exactly
# ONE of the four 64-byte phases is slow (~0.0019 vs ~0.0014).  WHICH phase
# depends on the function's own layout -- for this loop it is % 64 == 48; for
# netlib dgemv (where the effect was found) it was 16/32.  So the script
# reports the curve; do not assert a phase.
# Under --perf, slow vs fast: instructions identical, cycles +31%,
# stalled-cycles-frontend 17.7x.
set -u
cd "$(dirname "$0")"

MODE="${1:-}"
ALIGN=""
[ "$MODE" = "--fixed" ] && ALIGN="-falign-functions=64"

gfortran -O2 $ALIGN -c code_address.f -o dhry.o || exit 1
gcc -O2 -c driver.c -o driver.o || exit 1

# lsame/xerbla are netlib BLAS dependencies of dgemv; here they are stubs so
# the repro is self-contained (no LAPACK tree needed).
cat > stubs.f <<'EOF'
      LOGICAL FUNCTION LSAME(CA, CB)
      CHARACTER CA, CB
      LSAME = CA .EQ. CB
      RETURN
      END
      SUBROUTINE XERBLA(SRNAME, INFO)
      CHARACTER*(*) SRNAME
      INTEGER INFO
      RETURN
      END
EOF
gfortran -O2 -c stubs.f -o stubs.o || exit 1

build() {  # build <pad-bytes> <output>
  local pad="$1" out="$2"
  if [ "$pad" = "0" ]; then
    gcc -O2 driver.o dhry.o stubs.o -lgfortran -lm -o "$out" || return 1
  else
    printf '.section .text,"ax"\n.fill %s,1,0x90\n' "$pad" > "pad$pad.s"
    gcc -c "pad$pad.s" -o "pad$pad.o" 2>/dev/null
    gcc -O2 driver.o "pad$pad.o" dhry.o stubs.o -lgfortran -lm -o "$out" || return 1
  fi
}

PADS="0 16 32 48 64 80 96 112"
for p in $PADS; do build "$p" "d_$p" || exit 1; done

echo "link addresses (main must be constant across all of them):"
printf '  %-6s %-12s %-8s %-12s\n' pad dhry_ mod64 main
for p in $PADS; do
  a=$(nm "d_$p" | awk '$3=="dhry_"{print $1}')
  echo "  $p$(printf '%*s' $((6-${#p})) '') $a   $((16#$a % 64))$(printf '%*s' $((8-${#a}+${#a})) '')  $(nm "d_$p" | awk '$3=="main"{print $1}')"
done

if [ "$MODE" = "--perf" ]; then
  echo
  echo "counters (reps=3000):"
  for p in 0 48; do
    a=$(nm "d_$p" | awk '$3=="dhry_"{print $1}')
    printf '  pad=%-4s mod64=%-3s ' "$p" "$((16#$a % 64))"
    perf stat -e instructions,cycles,stalled-cycles-frontend \
      "./d_$p" 3000 >/dev/null 2>/tmp/rca_perf_$p.txt
    grep -E 'instructions|cycles|stalled-cycles-frontend' /tmp/rca_perf_$p.txt \
      | awk '{printf "%s=%s ", $2, $1}'
    echo
  done
fi

echo
echo "seconds per call, interleaved rounds:"
echo "  (one column per pad; expect ~0.0019 where mod64 is 16/32, ~0.0014 at 0/48)"
for r in 1 2 3 4 5; do
  printf '  r%s:' "$r"
  for p in $PADS; do printf '  %s' "$(./d_$p 50 2>/dev/null)"; done
  echo
done

rm -f pad*.s pad*.o stubs.f
