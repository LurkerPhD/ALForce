"""Run the transpiler on one or more sources into scratch, then content-aware
sync every generated .cpp/.h into gen/.

The pipeline's own stdout/stderr go to a per-test log (the screen keeps only
Ninja's COMMENT "[f2c] <name>", matching the original flow).  Files whose
bytes are unchanged are NOT copied -> their mtime is preserved -> CMake/Ninja
prunes the compile and diff downstream.

usage: convert.py <pipeline> <src>... -- <work> <out> <gen> <fc> [int8args...]
"""
import sys
import subprocess
import pathlib
import shutil
sep = sys.argv.index('--')
pipeline = sys.argv[1]
srcs = sys.argv[2:sep]
work, out, gen, fc, *extra = sys.argv[sep + 1:]
work_p, out_p, gen_p = pathlib.Path(work), pathlib.Path(out), pathlib.Path(gen)
work_p.mkdir(parents=True, exist_ok=True)
cmd = [sys.executable, pipeline, *srcs, '--work-dir', work,
       '--output-dir', out, '--force', '--fc', fc, *extra]
with (work_p / 'pipeline.log').open('w') as lf:
    r = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT)
if r.returncode != 0:
    sys.exit(r.returncode)
n = 0
# Recursive, preserving the relative layout: a multi-file check converts
# sources that share a basename in different subdirectories (eig/xerbla.f and
# blas/xerbla.f), and flattening them would drop one of the two outputs.
for f in sorted(out_p.rglob('*.cpp')) + sorted(out_p.rglob('*.h')):
    d = gen_p / f.relative_to(out_p)
    d.parent.mkdir(parents=True, exist_ok=True)
    if not d.exists() or d.read_bytes() != f.read_bytes():
        shutil.copy2(f, d)
        n += 1
# A marker for callers whose outputs cannot be enumerated: a multi-file check
# deliberately converts sources with the SAME basename (eig/xerbla.f and
# blas/xerbla.f), so per-file outputs collide in the build graph.  Touched
# only when something changed, so it still tracks content and prunes
# downstream exactly like the copied files do.
marker = gen_p / '.done'
if n or not marker.exists():
    marker.write_text('ok\n')
print(f"[f2c] {pathlib.Path(srcs[0]).stem}: {n} file(s) changed")
