"""Pure constant-folding helpers for compile-time array expressions and intrinsics."""

from __future__ import annotations

from collections.abc import Callable
from itertools import product
import math

from src.hir.semantic_values import (
    ConstArrayValue,
    DefaultKind,
    ExplicitCharacterLength,
    ExplicitKind,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    ScalarConstValue,
    SemanticConstValue,
)

ScalarUnaryFn = Callable[[str, ScalarConstValue], ScalarConstValue | None]
ScalarBinaryFn = Callable[[str, ScalarConstValue, ScalarConstValue], ScalarConstValue | None]
MAX_CONST_ARRAY_ELEMENTS = 1_000_000


def _prod(dims: tuple[int, ...]) -> int:
    total = 1
    for d in dims:
        if d <= 0:
            return 0
        total *= d
    return total


def _col_major_strides(shape: tuple[int, ...]) -> tuple[int, ...]:
    strides: list[int] = []
    acc = 1
    for d in shape:
        strides.append(acc)
        acc *= max(0, d)
    return tuple(strides)


def coerce_scalar_to_type(
    val: ScalarConstValue,
    target_type: IntrinsicTypeExpr,
) -> ScalarConstValue | None:
    """Convert a folded scalar constant to *target_type* following Fortran conversion rules."""
    cat = target_type.category
    if cat is IntrinsicCategory.INTEGER:
        if isinstance(val, bool) or not isinstance(val, (int, float, complex)):
            return None
        return int(val.real if isinstance(val, complex) else val)
    if cat is IntrinsicCategory.REAL:
        if isinstance(val, bool) or not isinstance(val, (int, float, complex)):
            return None
        return float(val.real if isinstance(val, complex) else val)
    if cat is IntrinsicCategory.COMPLEX:
        if isinstance(val, bool) or not isinstance(val, (int, float, complex)):
            return None
        return complex(val)
    if cat is IntrinsicCategory.LOGICAL:
        if not isinstance(val, bool):
            return None
        return val
    if cat is IntrinsicCategory.CHARACTER:
        if not isinstance(val, str):
            return None
        if (
            isinstance(target_type.character_length, ExplicitCharacterLength)
            and isinstance(target_type.character_length.expression, IntegerLiteral)
        ):
            clen = max(0, target_type.character_length.expression.value)
            return val.ljust(clen)[:clen]
        return val
    return None


def coerce_const_for_decl(
    val: SemanticConstValue,
    target_type: IntrinsicTypeExpr,
    shape: tuple[int, ...] | None,
    lower_bounds: tuple[int, ...] = (),
) -> SemanticConstValue | None:
    """Coerce a folded constant initializer to match a declaration's type and explicit shape."""
    if shape is None:
        if isinstance(val, ConstArrayValue):
            return None
        return coerce_scalar_to_type(val, target_type)
    lbs = lower_bounds if len(lower_bounds) == len(shape) else (1,) * len(shape)
    total = _prod(shape)
    if not isinstance(val, ConstArrayValue):
        elem = coerce_scalar_to_type(val, target_type)
        if elem is None:
            return None
        return ConstArrayValue(shape=shape, elements=(elem,) * total, lower_bounds=lbs)
    if val.shape != shape or len(val.elements) != total:
        return None
    elems: list[ScalarConstValue] = []
    for item in val.elements:
        conv = coerce_scalar_to_type(item, target_type)
        if conv is None:
            return None
        elems.append(conv)
    return ConstArrayValue(shape=shape, elements=tuple(elems), lower_bounds=lbs)


def default_scalar_for_type(texpr: IntrinsicTypeExpr) -> ScalarConstValue:
    """Return Fortran default scalar value (zero, false, blanks) for *texpr*."""
    if texpr.category is IntrinsicCategory.INTEGER:
        return 0
    if texpr.category is IntrinsicCategory.REAL:
        return 0.0
    if texpr.category is IntrinsicCategory.COMPLEX:
        return 0j
    if texpr.category is IntrinsicCategory.LOGICAL:
        return False
    if (
        isinstance(texpr.character_length, ExplicitCharacterLength)
        and isinstance(texpr.character_length.expression, IntegerLiteral)
    ):
        return " " * max(0, texpr.character_length.expression.value)
    return " "


def infer_const_array_element_type(
    arr: ConstArrayValue,
    *,
    kind_override: IntrinsicTypeExpr | None = None,
) -> IntrinsicTypeExpr | None:
    """Infer an IntrinsicTypeExpr from a folded ConstArrayValue's elements."""
    if kind_override is not None:
        return kind_override
    if not arr.elements:
        return None
    first = arr.elements[0]
    if isinstance(first, bool):
        return IntrinsicTypeExpr(IntrinsicCategory.LOGICAL, DefaultKind(), _no_char_len())
    if isinstance(first, int):
        return IntrinsicTypeExpr(IntrinsicCategory.INTEGER, DefaultKind(), _no_char_len())
    if isinstance(first, float):
        return IntrinsicTypeExpr(IntrinsicCategory.REAL, DefaultKind(), _no_char_len())
    if isinstance(first, complex):
        return IntrinsicTypeExpr(IntrinsicCategory.COMPLEX, DefaultKind(), _no_char_len())
    max_len = max(len(str(e)) for e in arr.elements)
    return IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER,
        ExplicitKind(IntegerLiteral(1, DefaultKind())),
        ExplicitCharacterLength(IntegerLiteral(max_len, DefaultKind())),
    )


def _no_char_len() -> ExplicitCharacterLength:
    return ExplicitCharacterLength(IntegerLiteral(0, DefaultKind()))


def apply_unary_semantic_const(
    op: str,
    val: SemanticConstValue,
    scalar_unary: ScalarUnaryFn,
) -> SemanticConstValue | None:
    """Apply unary *op* to a scalar or element-wise to a ConstArrayValue."""
    if not isinstance(val, ConstArrayValue):
        return scalar_unary(op, val)
    out: list[ScalarConstValue] = []
    for item in val.elements:
        res = scalar_unary(op, item)
        if res is None:
            return None
        out.append(res)
    return ConstArrayValue(shape=val.shape, elements=tuple(out), lower_bounds=(1,) * len(val.shape))


def apply_binary_semantic_const(
    op: str,
    lv: SemanticConstValue,
    rv: SemanticConstValue,
    scalar_binary: ScalarBinaryFn,
) -> SemanticConstValue | None:
    """Apply binary *op* across two scalars, two conformable arrays, or scalar/array broadcast."""
    if not isinstance(lv, ConstArrayValue) and not isinstance(rv, ConstArrayValue):
        return scalar_binary(op, lv, rv)
    if isinstance(lv, ConstArrayValue) and isinstance(rv, ConstArrayValue):
        if lv.shape != rv.shape or len(lv.elements) != len(rv.elements):
            return None
        out_both: list[ScalarConstValue] = []
        for le, re in zip(lv.elements, rv.elements):
            res = scalar_binary(op, le, re)
            if res is None:
                return None
            out_both.append(res)
        return ConstArrayValue(
            shape=lv.shape,
            elements=tuple(out_both),
            lower_bounds=(1,) * len(lv.shape),
        )
    if isinstance(lv, ConstArrayValue):
        assert not isinstance(rv, ConstArrayValue)
        out_l: list[ScalarConstValue] = []
        for le in lv.elements:
            res = scalar_binary(op, le, rv)
            if res is None:
                return None
            out_l.append(res)
        return ConstArrayValue(
            shape=lv.shape,
            elements=tuple(out_l),
            lower_bounds=(1,) * len(lv.shape),
        )
    assert isinstance(rv, ConstArrayValue) and not isinstance(lv, ConstArrayValue)
    out_r: list[ScalarConstValue] = []
    for re in rv.elements:
        res = scalar_binary(op, lv, re)
        if res is None:
            return None
        out_r.append(res)
    return ConstArrayValue(
        shape=rv.shape,
        elements=tuple(out_r),
        lower_bounds=(1,) * len(rv.shape),
    )


def eval_const_array_subscript(
    arr: ConstArrayValue,
    specs: tuple[int | ConstArrayValue | tuple[int | None, int | None, int | None], ...],
) -> SemanticConstValue | None:
    """Index or slice a ConstArrayValue using scalar ints, rank-1 int vectors, or triplets."""
    rank = len(arr.shape)
    if len(specs) != rank:
        return None
    lbs = arr.lower_bounds if len(arr.lower_bounds) == rank else (1,) * rank
    ubs = tuple(lb + ext - 1 for lb, ext in zip(lbs, arr.shape))
    strides = _col_major_strides(arr.shape)

    if all(isinstance(sp, int) and not isinstance(sp, bool) for sp in specs):
        flat = 0
        for dim_i, sp in enumerate(specs):
            assert isinstance(sp, int)
            if arr.shape[dim_i] <= 0 or not (lbs[dim_i] <= sp <= ubs[dim_i]):
                return None
            flat += (sp - lbs[dim_i]) * strides[dim_i]
        return arr.elements[flat]

    per_dim: list[list[int]] = []
    out_shape: list[int] = []
    for dim_i, sp in enumerate(specs):
        lb, ub, ext = lbs[dim_i], ubs[dim_i], arr.shape[dim_i]
        if isinstance(sp, int) and not isinstance(sp, bool):
            if ext <= 0 or not (lb <= sp <= ub):
                return None
            per_dim.append([sp - lb])
        elif isinstance(sp, ConstArrayValue):
            if len(sp.shape) != 1:
                return None
            offsets: list[int] = []
            for v in sp.elements:
                if not isinstance(v, int) or isinstance(v, bool) or ext <= 0 or not (lb <= v <= ub):
                    return None
                offsets.append(v - lb)
            per_dim.append(offsets)
            out_shape.append(len(offsets))
        elif isinstance(sp, tuple) and len(sp) == 3:
            raw_lo, raw_hi, raw_step = sp
            step = 1 if raw_step is None else raw_step
            if step == 0:
                return None
            if ext <= 0:
                chosen: list[int] = []
            else:
                lo = (lb if step > 0 else ub) if raw_lo is None else raw_lo
                hi = (ub if step > 0 else lb) if raw_hi is None else raw_hi
                if (step > 0 and lo > hi) or (step < 0 and lo < hi):
                    chosen = []
                else:
                    seq = list(range(lo, hi + (1 if step > 0 else -1), step))
                    if any(not (lb <= x <= ub) for x in seq):
                        return None
                    chosen = [x - lb for x in seq]
            per_dim.append(chosen)
            out_shape.append(len(chosen))
        else:
            return None

    if not out_shape:
        return None
    elems: list[ScalarConstValue] = []
    for rev_coord in product(*reversed(per_dim)):
        coord = tuple(reversed(rev_coord))
        flat = sum(c * st for c, st in zip(coord, strides))
        elems.append(arr.elements[flat])
    shp = tuple(out_shape)
    return ConstArrayValue(shape=shp, elements=tuple(elems), lower_bounds=(1,) * len(shp))


def eval_reshape_const(
    source: ConstArrayValue,
    shape_arr: ConstArrayValue,
    pad_arr: ConstArrayValue | None,
    order_arr: ConstArrayValue | None,
) -> ConstArrayValue | None:
    """Fold Fortran RESHAPE(SOURCE, SHAPE[, PAD, ORDER])."""
    if len(shape_arr.shape) != 1 or not (1 <= len(shape_arr.elements) <= 7):
        return None
    out_dims: list[int] = []
    for item in shape_arr.elements:
        if not isinstance(item, int) or isinstance(item, bool) or item < 0:
            return None
        out_dims.append(item)
    shp = tuple(out_dims)
    total = _prod(shp)
    if total > MAX_CONST_ARRAY_ELEMENTS:
        return None
    pool = list(source.elements)
    if len(pool) < total:
        if pad_arr is None or not pad_arr.elements:
            return None
        pad_len = len(pad_arr.elements)
        needed = total - len(pool)
        pool.extend(pad_arr.elements[idx % pad_len] for idx in range(needed))
    flat_src = pool[:total]
    if order_arr is None:
        return ConstArrayValue(shape=shp, elements=tuple(flat_src), lower_bounds=(1,) * len(shp))

    if len(order_arr.shape) != 1 or len(order_arr.elements) != len(shp):
        return None
    perm: list[int] = []
    for item in order_arr.elements:
        if not isinstance(item, int) or isinstance(item, bool):
            return None
        perm.append(item - 1)
    if sorted(perm) != list(range(len(shp))):
        return None
    strides = _col_major_strides(shp)
    out: list[ScalarConstValue | None] = [None] * total
    if total == 0:
        return ConstArrayValue(shape=shp, elements=(), lower_bounds=(1,) * len(shp))
    perm_dims = [shp[p] for p in perm]
    for src_idx, rev_pcoord in enumerate(product(*[range(d) for d in reversed(perm_dims)])):
        pcoord = tuple(reversed(rev_pcoord))
        dest_idx = 0
        for p_dim, c_val in zip(perm, pcoord):
            dest_idx += c_val * strides[p_dim]
        out[dest_idx] = flat_src[src_idx]
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != total:
        return None
    return ConstArrayValue(shape=shp, elements=final_elems, lower_bounds=(1,) * len(shp))


def eval_transpose_const(mat: ConstArrayValue) -> ConstArrayValue | None:
    """Fold Fortran TRANSPOSE(MATRIX) on a rank-2 constant array."""
    if len(mat.shape) != 2:
        return None
    rows, cols = mat.shape
    out: list[ScalarConstValue] = []
    for i in range(rows):
        for j in range(cols):
            out.append(mat.elements[i + j * rows])
    return ConstArrayValue(shape=(cols, rows), elements=tuple(out), lower_bounds=(1, 1))


def _identity_for_reduction(
    op_tag: str,
    sample: ScalarConstValue,
) -> ScalarConstValue | None:
    if op_tag == "SUM":
        if isinstance(sample, complex):
            return 0j
        if isinstance(sample, float):
            return 0.0
        if isinstance(sample, int) and not isinstance(sample, bool):
            return 0
        return None
    if op_tag == "PRODUCT":
        if isinstance(sample, complex):
            return 1 + 0j
        if isinstance(sample, float):
            return 1.0
        if isinstance(sample, int) and not isinstance(sample, bool):
            return 1
        return None
    if op_tag == "ANY":
        return False
    if op_tag == "ALL":
        return True
    if op_tag == "COUNT":
        return 0
    return None


def _fold_group(
    op_tag: str,
    vals: list[ScalarConstValue],
    sample: ScalarConstValue,
) -> ScalarConstValue | None:
    if op_tag == "COUNT":
        return sum(1 for v in vals if v is True)
    if op_tag == "ANY":
        return any(bool(v) for v in vals)
    if op_tag == "ALL":
        return all(bool(v) for v in vals)
    if op_tag == "SUM":
        acc = _identity_for_reduction("SUM", sample)
        if acc is None:
            return None
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float, complex)):
                return None
            acc = acc + v  # type: ignore[operator]
        return acc
    if op_tag == "PRODUCT":
        acc_p = _identity_for_reduction("PRODUCT", sample)
        if acc_p is None:
            return None
        for v in vals:
            if isinstance(v, bool) or not isinstance(v, (int, float, complex)):
                return None
            acc_p = acc_p * v  # type: ignore[operator]
        return acc_p
    if op_tag in ("MINVAL", "MAXVAL"):
        if not vals:
            if isinstance(sample, int) and not isinstance(sample, bool):
                return 2147483647 if op_tag == "MINVAL" else -2147483648
            if isinstance(sample, float):
                return math.inf if op_tag == "MINVAL" else -math.inf
            return None
        if all(isinstance(v, str) for v in vals):
            svals = [str(v) for v in vals]
            return min(svals) if op_tag == "MINVAL" else max(svals)
        if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            nvals = [v for v in vals if isinstance(v, (int, float))]
            return min(nvals) if op_tag == "MINVAL" else max(nvals)
        return None
    return None


def eval_reduction_const(
    op_tag: str,
    arr: ConstArrayValue,
    dim: int | None,
    mask: SemanticConstValue | None,
) -> SemanticConstValue | None:
    """Fold SUM/PRODUCT/MINVAL/MAXVAL/ANY/ALL/COUNT with optional DIM and MASK."""
    rank = len(arr.shape)
    if not arr.elements:
        if dim is not None and not (1 <= dim <= rank):
            return None
        if dim is None or rank <= 1:
            if op_tag == "COUNT":
                return 0
            if op_tag == "ANY":
                return False
            if op_tag == "ALL":
                return True
        return None
    sample = arr.elements[0]
    mask_flags: list[bool]
    if mask is None:
        mask_flags = [True] * len(arr.elements)
    elif isinstance(mask, bool):
        mask_flags = [mask] * len(arr.elements)
    elif isinstance(mask, ConstArrayValue):
        if mask.shape != arr.shape or not all(isinstance(e, bool) for e in mask.elements):
            return None
        mask_flags = [bool(e) for e in mask.elements]
    else:
        return None

    if dim is None:
        selected = [e for e, ok in zip(arr.elements, mask_flags) if ok]
        return _fold_group(op_tag, selected, sample)
    if not (1 <= dim <= rank):
        return None
    if rank == 1:
        selected = [e for e, ok in zip(arr.elements, mask_flags) if ok]
        return _fold_group(op_tag, selected, sample)

    strides = _col_major_strides(arr.shape)
    axis = dim - 1
    out_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    out_elems: list[ScalarConstValue] = []
    for rev_out in product(*[range(d) for d in reversed(out_dims)]):
        ocoord = list(reversed(rev_out))
        selected_slice: list[ScalarConstValue] = []
        for k in range(arr.shape[axis]):
            full = [*ocoord[:axis], k, *ocoord[axis:]]
            flat = sum(c * st for c, st in zip(full, strides))
            if mask_flags[flat]:
                selected_slice.append(arr.elements[flat])
        folded = _fold_group(op_tag, selected_slice, sample)
        if folded is None:
            return None
        out_elems.append(folded)
    return ConstArrayValue(shape=out_dims, elements=tuple(out_elems), lower_bounds=(1,) * len(out_dims))


def eval_dot_product_const(
    a: ConstArrayValue,
    b: ConstArrayValue,
) -> ScalarConstValue | None:
    """Fold DOT_PRODUCT(VECTOR_A, VECTOR_B)."""
    if len(a.shape) != 1 or len(b.shape) != 1 or a.shape != b.shape:
        return None
    if not a.elements:
        return 0
    if isinstance(a.elements[0], bool) and isinstance(b.elements[0], bool):
        return any(bool(x) and bool(y) for x, y in zip(a.elements, b.elements))
    total: int | float | complex = 0
    has_cplx = any(isinstance(x, complex) for x in (*a.elements, *b.elements))
    has_flt = any(isinstance(x, float) for x in (*a.elements, *b.elements))
    for x, y in zip(a.elements, b.elements):
        if isinstance(x, bool) or isinstance(y, bool) or not isinstance(x, (int, float, complex)) or not isinstance(y, (int, float, complex)):
            return None
        lx = x.conjugate() if isinstance(x, complex) else x
        total = total + (lx * y)
    if has_cplx:
        return complex(total)
    if has_flt:
        return float(total.real if isinstance(total, complex) else total)
    return total


def eval_matmul_const(
    a: ConstArrayValue,
    b: ConstArrayValue,
) -> ConstArrayValue | None:
    """Fold MATMUL(MATRIX_A, MATRIX_B) on rank-1/2 arrays."""
    ra, rb = len(a.shape), len(b.shape)
    if ra not in (1, 2) or rb not in (1, 2) or (ra == 1 and rb == 1):
        return None
    is_log = bool(a.elements and isinstance(a.elements[0], bool))
    if ra == 2 and rb == 2:
        m, k = a.shape
        k2, n = b.shape
        if k != k2:
            return None
        out: list[ScalarConstValue] = []
        for j in range(n):
            for i in range(m):
                if is_log:
                    acc_b = any(bool(a.elements[i + p * m]) and bool(b.elements[p + j * k]) for p in range(k))
                    out.append(acc_b)
                else:
                    acc_num: int | float | complex = 0
                    for p in range(k):
                        va, vb = a.elements[i + p * m], b.elements[p + j * k]
                        if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, complex)) or not isinstance(vb, (int, float, complex)):
                            return None
                        acc_num = acc_num + (va * vb)
                    out.append(acc_num)
        return ConstArrayValue(shape=(m, n), elements=tuple(out), lower_bounds=(1, 1))
    if ra == 2 and rb == 1:
        m, k = a.shape
        if k != b.shape[0]:
            return None
        out_mv: list[ScalarConstValue] = []
        for i in range(m):
            if is_log:
                out_mv.append(any(bool(a.elements[i + p * m]) and bool(b.elements[p]) for p in range(k)))
            else:
                acc_mv: int | float | complex = 0
                for p in range(k):
                    va, vb = a.elements[i + p * m], b.elements[p]
                    if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, complex)) or not isinstance(vb, (int, float, complex)):
                        return None
                    acc_mv = acc_mv + (va * vb)
                out_mv.append(acc_mv)
        return ConstArrayValue(shape=(m,), elements=tuple(out_mv), lower_bounds=(1,))
    # ra == 1 and rb == 2
    k = a.shape[0]
    k2, n = b.shape
    if k != k2:
        return None
    out_vm: list[ScalarConstValue] = []
    for j in range(n):
        if is_log:
            out_vm.append(any(bool(a.elements[p]) and bool(b.elements[p + j * k]) for p in range(k)))
        else:
            acc_vm: int | float | complex = 0
            for p in range(k):
                va, vb = a.elements[p], b.elements[p + j * k]
                if isinstance(va, bool) or isinstance(vb, bool) or not isinstance(va, (int, float, complex)) or not isinstance(vb, (int, float, complex)):
                    return None
                acc_vm = acc_vm + (va * vb)
            out_vm.append(acc_vm)
    return ConstArrayValue(shape=(n,), elements=tuple(out_vm), lower_bounds=(1,))


def eval_merge_const(
    tsrc: SemanticConstValue,
    fsrc: SemanticConstValue,
    mask: SemanticConstValue,
) -> SemanticConstValue | None:
    """Fold MERGE(TSOURCE, FSOURCE, MASK) for scalar and conformable array arguments."""
    arrays = [v for v in (tsrc, fsrc, mask) if isinstance(v, ConstArrayValue)]
    if not arrays:
        return (tsrc if mask else fsrc) if isinstance(mask, bool) else None
    ref_shape = arrays[0].shape
    if any(a.shape != ref_shape for a in arrays):
        return None
    total = len(arrays[0].elements)
    t_elems = tsrc.elements if isinstance(tsrc, ConstArrayValue) else (tsrc,) * total
    f_elems = fsrc.elements if isinstance(fsrc, ConstArrayValue) else (fsrc,) * total
    m_elems = mask.elements if isinstance(mask, ConstArrayValue) else (mask,) * total
    out: list[ScalarConstValue] = []
    for te, fe, me in zip(t_elems, f_elems, m_elems):
        if not isinstance(me, bool):
            return None
        out.append(te if me else fe)
    return ConstArrayValue(shape=ref_shape, elements=tuple(out), lower_bounds=(1,) * len(ref_shape))


def eval_pack_const(
    arr: ConstArrayValue,
    mask: SemanticConstValue,
    vec: ConstArrayValue | None,
) -> ConstArrayValue | None:
    """Fold PACK(ARRAY, MASK[, VECTOR])."""
    if isinstance(mask, bool):
        flags = [mask] * len(arr.elements)
    elif isinstance(mask, ConstArrayValue) and mask.shape == arr.shape and all(isinstance(x, bool) for x in mask.elements):
        flags = [bool(x) for x in mask.elements]
    else:
        return None
    picked = [e for e, ok in zip(arr.elements, flags) if ok]
    if vec is not None:
        if len(vec.shape) != 1 or len(vec.elements) < len(picked):
            return None
        picked.extend(vec.elements[len(picked) :])
    return ConstArrayValue(shape=(len(picked),), elements=tuple(picked), lower_bounds=(1,))


def eval_unpack_const(
    vec: ConstArrayValue,
    mask: ConstArrayValue,
    field_val: SemanticConstValue,
) -> ConstArrayValue | None:
    """Fold UNPACK(VECTOR, MASK, FIELD)."""
    if len(vec.shape) != 1 or not all(isinstance(x, bool) for x in mask.elements):
        return None
    total = len(mask.elements)
    if isinstance(field_val, ConstArrayValue):
        if field_val.shape != mask.shape:
            return None
        f_elems = list(field_val.elements)
    else:
        f_elems = [field_val] * total
    vi = 0
    out: list[ScalarConstValue] = []
    for m_flag, f_item in zip(mask.elements, f_elems):
        if m_flag:
            if vi >= len(vec.elements):
                return None
            out.append(vec.elements[vi])
            vi += 1
        else:
            out.append(f_item)
    return ConstArrayValue(shape=mask.shape, elements=tuple(out), lower_bounds=(1,) * len(mask.shape))


def eval_cshift_const(
    arr: ConstArrayValue,
    shift: int | ConstArrayValue,
    dim: int,
) -> ConstArrayValue | None:
    """Fold CSHIFT(ARRAY, SHIFT[, DIM])."""
    rank = len(arr.shape)
    if not (1 <= dim <= rank) or not arr.elements:
        return None
    axis = dim - 1
    extent = arr.shape[axis]
    if extent <= 0:
        return arr
    strides = _col_major_strides(arr.shape)
    out: list[ScalarConstValue | None] = [None] * len(arr.elements)
    slice_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    if isinstance(shift, int) and not isinstance(shift, bool):
        for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
            sc = list(reversed(rev_sc))
            for k in range(extent):
                src_k = (k + shift) % extent
                dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
    elif isinstance(shift, ConstArrayValue) and shift.shape == slice_dims:
        s_strides = _col_major_strides(slice_dims)
        for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
            sc = list(reversed(rev_sc))
            s_flat = sum(c * st for c, st in zip(sc, s_strides))
            sv = shift.elements[s_flat]
            if not isinstance(sv, int) or isinstance(sv, bool):
                return None
            for k in range(extent):
                src_k = (k + sv) % extent
                dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
    else:
        return None
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != len(arr.elements):
        return None
    return ConstArrayValue(shape=arr.shape, elements=final_elems, lower_bounds=(1,) * rank)


def eval_eoshift_const(
    arr: ConstArrayValue,
    shift: int | ConstArrayValue,
    boundary: SemanticConstValue | None,
    dim: int,
    default_elem: ScalarConstValue,
) -> ConstArrayValue | None:
    """Fold EOSHIFT(ARRAY, SHIFT[, BOUNDARY, DIM])."""
    rank = len(arr.shape)
    if not (1 <= dim <= rank) or not arr.elements:
        return None
    axis = dim - 1
    extent = arr.shape[axis]
    strides = _col_major_strides(arr.shape)
    slice_dims = arr.shape[:axis] + arr.shape[axis + 1 :]
    s_strides = _col_major_strides(slice_dims)
    out: list[ScalarConstValue | None] = [None] * len(arr.elements)
    for rev_sc in product(*[range(d) for d in reversed(slice_dims)]):
        sc = list(reversed(rev_sc))
        s_flat = sum(c * st for c, st in zip(sc, s_strides))
        if isinstance(shift, int) and not isinstance(shift, bool):
            sv = shift
        elif isinstance(shift, ConstArrayValue) and shift.shape == slice_dims:
            raw_sv = shift.elements[s_flat]
            if not isinstance(raw_sv, int) or isinstance(raw_sv, bool):
                return None
            sv = raw_sv
        else:
            return None
        if boundary is None:
            bval = default_elem
        elif not isinstance(boundary, ConstArrayValue):
            bval = boundary
        elif boundary.shape == slice_dims:
            bval = boundary.elements[s_flat]
        else:
            return None
        for k in range(extent):
            src_k = k + sv
            dst_flat = sum(c * st for c, st in zip([*sc[:axis], k, *sc[axis:]], strides))
            if 0 <= src_k < extent:
                src_flat = sum(c * st for c, st in zip([*sc[:axis], src_k, *sc[axis:]], strides))
                out[dst_flat] = arr.elements[src_flat]
            else:
                out[dst_flat] = bval
    final_elems = tuple(x for x in out if x is not None)
    if len(final_elems) != len(arr.elements):
        return None
    return ConstArrayValue(shape=arr.shape, elements=final_elems, lower_bounds=(1,) * rank)


def eval_spread_const(
    src: SemanticConstValue,
    dim: int,
    ncopies: int,
) -> ConstArrayValue | None:
    """Fold SPREAD(SOURCE, DIM, NCOPIES)."""
    n_c = max(0, ncopies)
    if not isinstance(src, ConstArrayValue):
        if dim != 1:
            return None
        return ConstArrayValue(shape=(n_c,), elements=(src,) * n_c, lower_bounds=(1,))
    src_rank = len(src.shape)
    if not (1 <= dim <= src_rank + 1):
        return None
    axis = dim - 1
    out_shape = src.shape[:axis] + (n_c,) + src.shape[axis:]
    if _prod(out_shape) > MAX_CONST_ARRAY_ELEMENTS:
        return None
    src_strides = _col_major_strides(src.shape)
    out: list[ScalarConstValue] = []
    for rev_oc in product(*[range(d) for d in reversed(out_shape)]):
        oc = list(reversed(rev_oc))
        sc = oc[:axis] + oc[axis + 1 :]
        flat = sum(c * st for c, st in zip(sc, src_strides))
        out.append(src.elements[flat])
    return ConstArrayValue(shape=out_shape, elements=tuple(out), lower_bounds=(1,) * len(out_shape))
