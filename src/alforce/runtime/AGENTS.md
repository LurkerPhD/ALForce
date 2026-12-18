# AGENTS.md — the C++ runtime (`src/alforce/runtime/`)

Rules for the header-only runtime. Repo-wide guidelines are in
[`../../../AGENTS.md`](../../../AGENTS.md); transpiler rules in
[`../../AGENTS.md`](../../AGENTS.md). Everything here is additional.

These headers are `#include`d by **every generated translation unit**, so a
mistake here is not local — it changes the code of the whole corpus.

## The four constraints

Each was learned from a measurement or a silent failure. The measurements are in
[`../../../docs/reference/`](../../../docs/reference/) and in the commits that
established them.

### 1. `-fno-strict-aliasing` is mandatory — and it changes how you write loops

The `void*` ABI requires it, so the compiler **may not** assume a store through
one pointer misses another. A naive element-wise loop over separate buffers
therefore compiles to **scalar** `movsd`/`addsd`. Holding the operand pointers in
`__restrict` locals restores `movupd`/`addpd`.

The promise must be true **by construction**: only use `restrict` when the
destination is an array the operator just allocated. There is no `restrict`
where the operand IS the destination (e.g. the accumulators' `to_arr()`), and
none should be added.

### 2. A custom allocator loses libstdc++'s bulk-initialisation path

`vector::resize` uses `__uninitialized_default_n` **only** for `std::allocator`.
For any other allocator it drives a per-element `construct` loop instead — and a
no-op `construct` does not remove the loop, it only makes each step do nothing.
`arr(dims)` resizes an empty vector, so every owning construction takes that path.

This is a permanent cost of `_no_init_allocator`, not a bug to fix by changing
the allocator.

### 3. The container's storage must not MOVE on shrink

`arr` hands out `_p` and view pointers into its own buffer. A container that
reallocates when the size *shrinks* leaves those pointers dangling, and the
failure surfaces as heap corruption somewhere unrelated. Grow only when capacity
runs out; `std::vector` keeps the address on shrink, and any replacement must too.

### 4. Never put a foreign BLAS on a corpus's link line

The vendored library (`3rd/openblas/`) is for the e2e suite's speed only. A
corpus that ships its own Fortran runtime and BLAS is miscompiled or made
non-deterministic by a second one, and the collision is **silent** — link order
decides the winner. MATMUL has a portable kernel for exactly this reason;
`-DF2C_NO_BLAS` selects it and must travel with the missing link.

## Runtime test cases

`tests/runtime/*.cpp` are self-contained probes. Each `#include`s the headers and
asserts a runtime contract; `check.h` holds the shared assertions. They run
through the normal harness (they are a test *kind*, not a separate runner):

```bash
python3 scripts_v2/test.py run --filter <name>     # one probe by name
python3 scripts_v2/test.py run                     # everything, including these
```

A runtime probe is **never cached** — its verdict is a statement about these
headers right now, so changing a header always re-runs it.

## Do not

- **Do not add a Fortran concept here.** The runtime knows C++; Fortran semantics
  belong in `src/lowering/`. A header that starts speaking about Fortran
  declarations is the layering violation in
  [`../../../docs/architecture/ir-layers.md`](../../../docs/architecture/ir-layers.md).
- **Do not write `T* p = a.data()` and then assume `p` survives a `resize`.**
  See constraint 3. Views are only valid while the container's storage is.
- **Do not re-derive a shape.** Bounds and extents are the container's own
  accessors (`extent`, `lbound`, `size`, `capacity`); recomputing them from first
  principles in a second place is how two readers start disagreeing.

## Reference

| You need | Read |
|---|---|
| Every header's API, class by class | [`../../../docs/kernel/runtime.md`](../../../docs/kernel/runtime.md) |
| `common.h` type aliases, ABI macros | [`../../../docs/reference/runtime-and-abi.md`](../../../docs/reference/runtime-and-abi.md) |
| Why MATMUL has two kernels, and the corpora's link line | [`../../../docs/reference/`](../../../docs/reference/) |
| Layering rules this directory must respect | [`../../../docs/architecture/ir-layers.md`](../../../docs/architecture/ir-layers.md) |

## Report what is true, not what pleases

The root [`AGENTS.md`](../../../AGENTS.md) §3 states this in full. In these headers
it has a specific form: a generic that silently accepts a type it cannot
represent is not a fix, however convenient it is to claim one.

- **Never open with agreement, and never soften a finding** to match what the
  reader appears to want — least of all to describe an overload or a
  conversion that would mask a wrong declaration as a "fix".
- **Say which shape is measured and which is inferred.** `sizeof` on the real
  headers, or a probe that runs; not "it should be layout-compatible".
- A later measurement beats an earlier statement: retract the old one out loud.
