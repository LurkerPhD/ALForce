"""Run the transpiler on one or more sources into scratch, then content-aware
sync every generated .cpp/.h into gen/.

The pipeline's own stdout/stderr go to a per-test log (the screen keeps only
Ninja's COMMENT "[f2c] <name>", matching the original flow).  Files whose
bytes are unchanged are NOT copied -> their mtime is preserved -> CMake/Ninja
prunes the compile and diff downstream.

A conversion that produced no C++ for a source the pipeline accepted must FAIL
this edge.  step6_transpile writes a fallback header and exits 0 for a file it
could not lower (that fallback contract is what the corpus build relies on),
so this process saw returncode 0 and used to copy whatever .h was produced and
exit 0 as well: Ninja printed no FAILED line for that test, and the verdict.txt
of an earlier era — from when the .cpp did exist — still read PASS, so the gate
reported a green test whose conversion produces no C++ at all.

usage: convert.py <pipeline> <src>... -- <work> <out> <gen> <fc> [int8args...]
"""
import json
import os
import pathlib
import shutil
import sys


def _missing_conversion(work_p):
    """Why the conversion produced no C++ for an accepted source, or None.

    Both halves are the pipeline's OWN structured reports, and both are
    written at the end of the run just made, so neither can be stale: a
    non-zero pipeline exit was handled by the caller before this is called.

      * ``parse.json``    — ``files[].status == 'ok'``: the sources the
        pipeline took up.
      * ``generate.json`` — ``files[]``: the sources it emitted a .cpp/.h pair
        for.  step6_transpile builds that list in lockstep with the files
        (``_write_output_files`` walks ``ctx._emitted``, a dict keyed by
        source path), so exactly one entry means one written .cpp.

    "Accepted but not emitted" is the pipeline's own definition of a failed
    conversion — the same predicate makes step6 record "no output from
    pipeline" and write a fallback header INSTEAD of the .cpp.  Reading it
    from these two reports keeps this off stdout-message parsing; the
    ``[FAIL] <name>.cpp — generator error, no .cpp produced`` line is only
    the human-readable echo of the same fact.

    Entries carry basenames, not paths, so the COUNT is what decides (a
    multi-file check may convert two sources of one basename, so the list is
    NOT folded into a set — both of its entries are real .cpp files); the
    names are reported for the reader only.
    """
    parse = json.loads((work_p / 'parse.json').read_text())
    gen = json.loads((work_p / 'generate.json').read_text())
    accepted = [pathlib.Path(f['source_path']).stem
                for f in parse.get('files', [])
                if f.get('status') == 'ok' and f.get('source_path')]
    converted = [pathlib.Path(f['file']).stem for f in gen.get('files', [])]
    if len(converted) >= len(accepted):
        return None
    missing = sorted(set(accepted) - set(converted))
    names = f" ({', '.join(missing)})" if missing else ""
    return (f"{len(accepted) - len(converted)} of {len(accepted)} source(s) "
            f"produced no .cpp{names}")


sep = sys.argv.index('--')
pipeline = sys.argv[1]
srcs = sys.argv[2:sep]
work, out, gen, fc, *extra = sys.argv[sep + 1:]
work_p, out_p, gen_p = pathlib.Path(work), pathlib.Path(out), pathlib.Path(gen)
work_p.mkdir(parents=True, exist_ok=True)
pipeline_args = [*srcs, '--work-dir', work,
                 '--output-dir', out, '--force', '--fc', fc, *extra]
log_file = work_p / 'pipeline.log'


def _run_via_server(sock_path: str) -> int | None:
    import socket
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(sock_path)
            payload = json.dumps({
                'argv': pipeline_args,
                'log': str(log_file),
                'cwd': os.getcwd(),
            }) + '\n'
            sock.sendall(payload.encode('utf-8'))
            sock.shutdown(socket.SHUT_WR)
            chunks = []
            while True:
                data = sock.recv(256)
                if not data:
                    break
                chunks.append(data)
            resp = b''.join(chunks).decode('ascii', errors='replace').strip()
            return int(resp) if resp else None
        finally:
            sock.close()
    except (OSError, ValueError):
        return None


rc = None
sock_path = os.environ.get('F2C_CONVERT_SOCKET')
# Multi-file conversions spawn multiprocessing.Pool(fork) inside step3_parse,
# which can deadlock on inherited futex state inside a forked convert_server
# worker. Route only single-file conversions through the fork zygote.
if sock_path and len(srcs) == 1:
    rc = _run_via_server(sock_path)

if rc is None:
    import subprocess
    cmd = [sys.executable, pipeline, *pipeline_args]
    with log_file.open('w') as lf:
        r = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT)
    rc = r.returncode

if rc != 0:
    sys.exit(rc)
# Fail the edge BEFORE copying anything: a conversion that produced no C++ has
# no output to sync, and the files already in gen/ are exactly the stale ones
# this check exists to stop a verdict from being read against.
missing = _missing_conversion(work_p)
if missing:
    print(f"[f2c] {pathlib.Path(srcs[0]).stem}: {missing} — conversion failed",
          file=sys.stderr)
    sys.exit(1)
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
