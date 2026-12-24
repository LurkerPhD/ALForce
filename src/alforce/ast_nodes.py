"""
Fortran AST node definitions.

These define the Abstract Syntax Tree structure for both Fortran and C++
intermediate representations used throughout the pipeline.
"""

from dataclasses import dataclass, field
from typing import Any, Optional, Callable
from enum import Enum, auto
import re


# ═══════════════════════════════════════════════════════════════════
# AST → dict — the ONE statement of what an AST node serializes to
# ═══════════════════════════════════════════════════════════════════
# An AST node's dict form is what the parse step publishes and what every
# consumer of ``ast_to_dict`` reads.  It has two producers: that step, for a
# whole unit, and the PARSER itself, for the expression trees it stores on
# a node whose fields are plain dicts (an I/O statement's specifier
# expressions).  The second one used to be a hand-written copy per node
# type, and a copy of a field list is a copy that goes stale: its ``Literal``
# arm carried ``value``/``lit_type``/``raw`` and dropped ``kind``, so
# ``2_8`` arrived at the HIR as a bare ``2`` and — when the build's default
# integer was also 8 — the mistake was invisible until a 4-byte literal
# appeared next to it (measured: gap_dg_iostat_4's
# ``write(2_8*int(huge(0_4),kind=8)+9_8, ...)`` under ``-i8``, where
# ``huge(0_4)`` became ``huge(f2c_i8(0))`` and the unit number never
# exceeded the unit table).
#
# So the shape is stated ONCE, here, beside the classes it describes: a
# dataclass node serializes every DECLARED field plus the dynamic ones in
# ``__dict__``, and a plain node serializes its ``__dict__``.  One writer,
# and a field added to a node reaches the dict without anyone remembering to
# add it to a list.
_PRIMITIVE_TYPES: frozenset[type[Any]] = frozenset((str, int, float, bool, type(None)))
_DATACLASS_FIELD_NAMES_CACHE: dict[type[Any], tuple[tuple[str, ...], frozenset[str], tuple[tuple[str, Any], ...]]] = {}
_IS_DATACLASS_CACHE: dict[type[Any], bool] = {}


def ast_node_to_dict(node: Any, record_encoder: Callable[[Any], Any] | None = None) -> Any:
    """Serialize an AST node (or a list of them) to a JSON-compatible dict."""
    if record_encoder is None:
        vt = type(node)
        if vt in _PRIMITIVE_TYPES:
            return node
        if vt is list or vt is tuple:
            prims = _PRIMITIVE_TYPES
            return [v if type(v) in prims else ast_node_to_dict(v, None) for v in node]
        if vt is dict:
            return {k: ast_node_to_dict(v, None) for k, v in node.items()}
        is_dc = _IS_DATACLASS_CACHE.get(vt)
        if is_dc is None:
            is_dc = hasattr(vt, "__dataclass_fields__")
            _IS_DATACLASS_CACHE[vt] = is_dc
        if is_dc:
            return _dataclass_node_to_dict(node, None)
        if hasattr(node, "__dict__"):
            return _plain_node_to_dict(node, None)
        return node
    encoded = record_encoder(node)
    if encoded is not node:
        return encoded
    if type(node) in _PRIMITIVE_TYPES:
        return node
    if isinstance(node, (list, tuple)):
        return [ast_node_to_dict(n, record_encoder) for n in node]
    if isinstance(node, dict):
        return {k: ast_node_to_dict(v, record_encoder) for k, v in node.items()}
    if hasattr(node, '__dataclass_fields__'):
        return _dataclass_node_to_dict(node, record_encoder)
    if hasattr(node, '__dict__'):
        return _plain_node_to_dict(node, record_encoder)
    return node


def _node_field_to_dict(value: Any, record_encoder: Callable[[Any], Any] | None = None) -> Any:
    if record_encoder is None and type(value) in _PRIMITIVE_TYPES:
        return value
    if isinstance(value, (list, tuple)):
        return [ast_node_to_dict(v, record_encoder) for v in value]
    if isinstance(value, (set, frozenset)):
        return [ast_node_to_dict(v, record_encoder) for v in value]
    if hasattr(value, '__dataclass_fields__') or hasattr(value, '__dict__'):
        return ast_node_to_dict(value, record_encoder)
    if isinstance(value, dict):
        return ast_node_to_dict(value, record_encoder)
    return value


def _dataclass_node_to_dict(node: Any, record_encoder: Callable[[Any], Any] | None = None) -> dict:
    cls = type(node)
    cached = _DATACLASS_FIELD_NAMES_CACHE.get(cls)
    if cached is None:
        fnames = tuple(cls.__dataclass_fields__)
        fgetters = tuple((fn, getattr(cls, fn).__get__ if hasattr(cls, "__slots__") and hasattr(cls, fn) else __import__("operator").attrgetter(fn)) for fn in fnames)
        cached = (fnames, frozenset(fnames), fgetters)
        _DATACLASS_FIELD_NAMES_CACHE[cls] = cached
    field_names, field_set, field_getters = cached
    dynamic_fields = getattr(node, "__dict__", None)
    prims = _PRIMITIVE_TYPES
    if record_encoder is None and dynamic_fields is not None and len(dynamic_fields) >= len(field_names):
        is_dc_cache = _IS_DATACLASS_CACHE
        is_dc_get = is_dc_cache.get
        result: dict[str, Any] = {"__type__": dynamic_fields.get("__type__", cls.__name__)}
        for field_name, value in dynamic_fields.items():
            if field_name == "__type__":
                continue
            if field_name == "node_type":
                if value is not None:
                    result["node_type"] = value.value if type(value) is NodeType else (value.value if hasattr(value, "value") else value)
                continue
            vt = type(value)
            if vt in prims:
                result[field_name] = value
            elif vt is list or vt is tuple:
                if not value:
                    result[field_name] = []
                else:
                    out_l: list[Any] = []
                    for v in value:
                        ivt = type(v)
                        if ivt in prims:
                            out_l.append(v)
                        else:
                            iv_dc = is_dc_get(ivt)
                            if iv_dc is None:
                                iv_dc = hasattr(ivt, "__dataclass_fields__")
                                is_dc_cache[ivt] = iv_dc
                            out_l.append(_dataclass_node_to_dict(v, None) if iv_dc else ast_node_to_dict(v, None))
                    result[field_name] = out_l
            else:
                is_dc = is_dc_get(vt)
                if is_dc is None:
                    is_dc = hasattr(vt, "__dataclass_fields__")
                    is_dc_cache[vt] = is_dc
                if is_dc:
                    result[field_name] = _dataclass_node_to_dict(value, None)
                else:
                    result[field_name] = _node_field_to_dict(value, None)
        return result
    result = {"__type__": dynamic_fields.get("__type__", cls.__name__) if dynamic_fields else cls.__name__}
    if record_encoder is None:
        for field_name, getter in field_getters:
            value = getter(node)
            if field_name == "node_type":
                if value is not None:
                    result["node_type"] = value.value if hasattr(value, "value") else value
                continue
            vt = type(value)
            if vt in prims:
                result[field_name] = value
            elif vt is list or vt is tuple:
                result[field_name] = [ast_node_to_dict(v, None) for v in value] if value else []
            else:
                result[field_name] = _node_field_to_dict(value, None)
    else:
        for field_name, getter in field_getters:
            value = getter(node)
            if field_name == "node_type":
                if value is not None:
                    result["node_type"] = value.value if hasattr(value, "value") else value
                continue
            result[field_name] = _node_field_to_dict(value, record_encoder)
    # Dynamic attributes set at runtime (e.g. loop_name on EXIT/CYCLE nodes)
    # live in __dict__ but are not declared dataclass fields.
    if dynamic_fields and not (dynamic_fields.keys() <= field_set):
        for key, value in dynamic_fields.items():
            if key in field_set or key in result:
                continue
            if key == "node_type":
                continue
            result[key] = _node_field_to_dict(value, record_encoder)
    return result


def _plain_node_to_dict(node: Any, record_encoder: Callable[[Any], Any] | None = None) -> dict:
    result = {}
    for key, value in node.__dict__.items():
        if key == "node_type":
            result["node_type"] = (value.value
                                   if hasattr(value, 'value') else value)
        else:
            result[key] = _node_field_to_dict(value, record_encoder)
    return result


# ═══════════════════════════════════════════════════════════════════
# Fortran literal text — a LEXICAL fact, so it lives below both the parser
# and the type mapper.
# ═══════════════════════════════════════════════════════════════════
# A literal KIND suffix: ``_8`` (digit form, F2018 7.1.5.1 — the suffix is
# a digit string naming the byte width) or ``_r8`` / ``_dp`` (named form).
_LITERAL_KIND_SUFFIX_RE = re.compile(r'_(?P<suffix>\d+|[A-Za-z]\w*)$')


def split_literal_kind_suffix(text: str) -> "tuple[str, int]":
    """Split a Fortran literal KIND suffix off a literal's source text.

    Returns ``(text_without_suffix, kind)``; *kind* is the byte width named
    by a DIGIT suffix, or 0 when there is no suffix or the suffix is a named
    KIND (``_r8`` / ``_dp`` — the parser folds those into the literal's
    ``lit_type`` before lowering sees it).

    Both spellings must be stripped before the value is emitted as a C++
    literal: a leaked digit suffix turns the literal into an invalid
    user-defined literal (``1.5E0_8f``, ``2.5_8``), which the C++ compiler
    rejects while the pipeline still reports success.

    Single authority for the strip — lowering (``expr_hir._lower_literal``)
    and the PARAMETER renderer (``type_mapping.literal_to_cpp``) both call it,
    so the two can never disagree about what a Fortran literal's text is.

    ``'1.5'`` → ``('1.5', 0)``; ``'1.5_8'`` → ``('1.5', 8)``;
    ``'1.5E0_8'`` → ``('1.5E0', 8)``; ``'1.5_r8'`` → ``('1.5', 0)``.
    """
    m = _LITERAL_KIND_SUFFIX_RE.search(text)
    if m is None:
        return text, 0
    suffix = m.group('suffix')
    kind = int(suffix) if suffix.isdigit() else 0
    return text[:m.start()], kind


class NodeType(Enum):
    """Top-level node types."""
    PROGRAM = auto()
    SUBROUTINE = auto()
    FUNCTION = auto()
    BLOCK_DATA = auto()
    MODULE = auto()
    # Statements
    DECLARATION = auto()
    ASSIGNMENT = auto()
    CALL = auto()
    IF_BLOCK = auto()
    DO_LOOP = auto()
    DO_WHILE = auto()
    GOTO = auto()
    COMPUTED_GOTO = auto()
    ASSIGNED_GOTO = auto()
    ARITHMETIC_IF = auto()
    RETURN = auto()
    STOP = auto()
    PAUSE = auto()
    CONTINUE = auto()
    CYCLE = auto()
    EXIT = auto()
    WRITE = auto()
    READ = auto()
    PRINT = auto()
    OPEN = auto()
    CLOSE = auto()
    REWIND = auto()
    BACKSPACE = auto()
    ENDFILE = auto()
    INQUIRE = auto()
    FORMAT = auto()
    DATA = auto()
    ENTRY = auto()
    WHERE = auto()
    FORALL = auto()
    SELECT_CASE = auto()
    BLOCK_CONSTRUCT = auto()
    ALLOCATE = auto()
    DEALLOCATE = auto()
    NULLIFY = auto()
    # Expressions
    BINARY_OP = auto()
    UNARY_OP = auto()
    LITERAL = auto()
    IDENTIFIER = auto()
    ARRAY_REF = auto()
    FUNCTION_CALL = auto()
    INTRINSIC_CALL = auto()
    STRING_CONCAT = auto()
    MEMBER_ACCESS = auto()
    TYPE_DECLARATION = auto()
    STRUCTURE_DECLARATION = auto()
    INTERFACE = auto()
    USE = auto()
    CPP_DIRECTIVE = auto()  # C preprocessor directive (#ifdef/#else/#endif/...)
    # Appended AFTER CPP_DIRECTIVE so every pre-existing member keeps the
    # integer value serialized intermediates already carry.
    ASSOCIATE_CONSTRUCT = auto()
    # Likewise appended last: an OpenMP sentinelled directive (F2018 6.2).
    OMP_DIRECTIVE = auto()
    # Likewise appended last: SELECT TYPE / SELECT RANK (F2018 11.1.3).
    # Reusing SELECT_CASE would be a lie — the construct is a different
    # statement with different branch guards.
    SELECT_TYPE = auto()
    # Likewise appended last: the SUBMODULE program unit (F2018 R1416).
    # It shares the MODULE body machinery but is not a MODULE — no USE names
    # it, and its entities belong to a scope of its own.
    SUBMODULE = auto()
    # Appended last: module PUBLIC/PRIVATE accessibility statement and F2018 IMPORT.
    ACCESSIBILITY_STMT = auto()
    IMPORT_STMT = auto()


# ── AST Node base ──────────────────────────────────────────────────

@dataclass
class ASTNode:
    """Base class for all AST nodes."""
    node_type: NodeType = field(default=NodeType.DECLARATION)
    line: int = 0
    col: int = 0
    source_file: str = ""
    label: int = 0  # Fortran statement label (0 = no label)


# ── Top-level program units ────────────────────────────────────────

@dataclass
class Program(ASTNode):
    name: str = ""
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)  # internal procedures (F90)

    def __post_init__(self) -> None:
        self.node_type = NodeType.PROGRAM


@dataclass
class Subroutine(ASTNode):
    name: str = ""
    params: list = field(default_factory=list)
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    alternate_returns: int = 0  # number of * alternate return labels
    is_entry: bool = False       # True when parsed from an ENTRY statement
    result_name: str = ""        # ENTRY's RESULT(name) clause (empty if none)
    is_elemental: bool = False
    is_pure: bool = False
    is_bind_c: bool = False           # BIND(C): C calling convention
    bind_c_name: str = ""             # BIND(C, NAME='x'): the C linker symbol
    bind_c_name_expr: Any = None      # BIND(C, NAME=<const-expr>): the expression AST
    # The module/submodule whose INTERFACE BLOCK declared this procedure, when
    # that is not the unit it is written in.  A separate module procedure may
    # be implemented in a SUBMODULE while its interface body sits in an
    # ANCESTOR scope (F2018 15.4.3.2 / 15.6.2.5), and the declaring scope is
    # what the emitted symbol is mangled with — see
    # ``_parse_module_procedure_body``.  Empty means "the containing unit".
    module_scope: str = ""
    body_pos: int = -1  # Index in parent body (for ENTRY points)

    def __post_init__(self) -> None:
        self.node_type = NodeType.SUBROUTINE


@dataclass
class Function(ASTNode):
    name: str = ""
    params: list = field(default_factory=list)
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    return_type: str = ""  # INTEGER, REAL, etc.
    return_kind: int = 0
    is_elemental: bool = False
    is_pure: bool = False
    is_bind_c: bool = False           # BIND(C): C calling convention
    bind_c_name: str = ""             # BIND(C, NAME='x'): the C linker symbol
    bind_c_name_expr: Any = None      # BIND(C, NAME=<const-expr>): the expression AST
    result_name: str = ""  # Name from RESULT(result_name) clause
    # Declaring scope of a separate module procedure whose interface body is
    # in an ancestor — see ``Subroutine.module_scope``.
    module_scope: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.FUNCTION


@dataclass
class BlockData(ASTNode):
    name: str = ""  # empty for unnamed
    body: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.BLOCK_DATA


@dataclass
class Module(ASTNode):
    name: str = ""
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)
    private_default: bool = False      # bare `private` → default visibility is private
    private_names: list = field(default_factory=list)  # `private :: a, b`
    public_names: list = field(default_factory=list)   # `public :: a, b`

    def __post_init__(self) -> None:
        self.node_type = NodeType.MODULE


@dataclass
class Submodule(ASTNode):
    """Fortran SUBMODULE unit: ``SUBMODULE (parent-identifier) name``.

    F2018 R1416/R1417.  The header has TWO names and both are load-bearing:

    * ``parent-identifier`` (R1418) is ``ancestor-module-name
      [ : parent-submodule-name ]`` — the scope this submodule extends.  Its
      entities are visible here by host association, and it may hold the
      interface body that declares a ``module procedure`` this submodule
      implements (15.4.3.2).
    * ``submodule-name`` — the name of the scope this unit itself opens, which
      is what every entity DECLARED here is emitted under.

    A submodule is modelled separately from `Module` rather than as one with a
    flag: no USE statement may name it, so nothing that walks the module graph
    may find it, while it still needs the module body machinery (a
    specification part, CONTAINS, ``module procedure`` bodies).
    """
    name: str = ""                  # submodule-name
    ancestor_module: str = ""       # ancestor-module-name (the ROOT module)
    parent_submodule: str = ""      # parent-submodule-name (absent → "")
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)
    private_default: bool = False
    private_names: list = field(default_factory=list)
    public_names: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.SUBMODULE




@dataclass
class FortranType:
    """Base Fortran type representation.

    Common fields shared by all type kinds.  Direct instantiation
    is fine for simple/unknown cases; prefer subclasses when the
    type structure is known.
    """
    base: str = ""             # INTEGER, REAL, DOUBLE PRECISION, COMPLEX, LOGICAL, CHARACTER, TYPE(name)
    kind: int = 0              # KIND value (0 = default)
    length: int = 0            # CHARACTER length
    length_specified: bool = False  # True when the declaration WROTE a LEN
                               # (``CHARACTER(LEN=0)`` / ``CHARACTER*0``).
                               # ``length == 0`` alone cannot say it: a bare
                               # ``CHARACTER`` also carries 0 there, and the
                               # standard gives that the default LEN of 1
                               # (F2018 7.4.4.2).  Without this flag an
                               # explicit zero length was silently compiled
                               # as a 1-character object (measured:
                               # ``character(len=0) :: t0``,
                               # gfortran.dg/repeat_2.f90, where
                               # ``REPEAT(t0,1)`` became one blank).
    deferred: bool = False     # True for CHARACTER(LEN=:) — the length type
                               # parameter is deferred (allocatable/pointer)
    is_array: bool = False
    dimensions: list = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialize to JSON-compatible dict."""
        d = {
            "base": self.base,
            "kind": self.kind,
            "length": self.length,
            "length_specified": self.length_specified,
            "deferred": self.deferred,
            "is_array": self.is_array,
            "dimensions": list(self.dimensions),
        }
        # Annotate with the concrete subclass name for dispatch
        d["__type__"] = type(self).__name__
        return d

    @staticmethod
    def from_dict(d: dict) -> 'FortranType':
        """Deserialize from dict, dispatching to the right subclass."""
        kind_map = {
            "ScalarType": ScalarType,
            "CharacterType": CharacterType,
            "ArrayType": ArrayType,
            "DerivedType": DerivedType,
        }
        cls = kind_map.get(d.get("__type__", ""), FortranType)
        # Filter fields to only those the target class accepts
        valid_fields = set(cls.__dataclass_fields__) & set(d.keys())
        kwargs = {k: v for k, v in d.items() if k in valid_fields and k != "__type__"}
        # Special handling for nested element_type in ArrayType
        if issubclass(cls, ArrayType) and "element_type" in d and isinstance(d["element_type"], dict):
            kwargs["element_type"] = FortranType.from_dict(d["element_type"])
        # Special handling for nested members in DerivedType
        if issubclass(cls, DerivedType) and "members" in d:
            kwargs["members"] = {
                k: FortranType.from_dict(v) if isinstance(v, dict) else v
                for k, v in kwargs.get("members", {}).items()
            }
        return cls(**kwargs)

    @staticmethod
    def from_decl(var_type: str, kind: int, length: int,
                  dimension: Optional[list] = None,
                  deferred: bool = False,
                  length_specified: bool = False) -> 'FortranType':
        """Create from legacy Declaration fields, returning the best subtype.

        ``dimension`` is a list of dimension specs, so its absence is spelled
        ``None`` — the body reaches the same state for either (``bool(None)``
        and ``bool([])`` both mean "not an array"; ``list(None)`` is never
        reached because the ``else []`` branch supplies the empty list).

        For CHARACTER, ``kind`` is its KIND type parameter — an independent
        type parameter from the LEN carried in ``length``, and the one that
        ``KIND_TO_BYTE_SIZE`` keys on.
        """
        upper = var_type.upper()
        # A ``*N`` kind suffix written ON the type text (``REAL*8``,
        # ``INTEGER*4``) states the same kind parameter the separate
        # ``kind`` argument carries, and Fortran allows both spellings
        # (F2018 R705 ``kind-param`` is ``digit-string`` or a named
        # constant).  Folding it here is what makes the ONE published type
        # TEXT a complete statement of the declaration: a producer that has
        # only the text — an INTERFACE body's result/parameter declaration,
        # whose published form is a string — would otherwise lose the kind,
        # and a call through that dummy was cast to a default-width function
        # pointer (measured: gap_dg_interface_19's ``real(kind=8) function
        # a(x)`` inside an INTERFACE block, read as ``f2c_r4(*)(void*)``).
        # An explicit ``kind`` argument still wins: it is the declaration's
        # own field, and the text form is the fallback for producers that
        # have no field to carry.
        if not kind and "*" in upper:
            _base, _, _k = upper.rpartition("*")
            if _base and _k.isdigit() and int(_k) > 0:
                upper = _base
                kind = int(_k)
        is_arr = bool(dimension)
        dims = list(dimension) if dimension else []
        if upper == "CHARACTER":
            return CharacterType(base="CHARACTER", kind=kind, length=length,
                                 length_specified=length_specified,
                                 deferred=deferred, is_array=is_arr,
                                 dimensions=dims)
        if upper.startswith("TYPE("):
            return DerivedType(base=var_type, is_array=is_arr, dimensions=dims)
        if is_arr:
            # For arrays, create an ArrayType wrapping the element type
            elem = ScalarType(base=upper, kind=kind, length=length)
            return ArrayType(
                base=upper, kind=kind, length=length,
                is_array=True, dimensions=dims,
                element_type=elem,
            )
        return ScalarType(base=upper, kind=kind, length=length)


@dataclass
class ScalarType(FortranType):
    """Explicit scalar type (INTEGER, REAL, DOUBLE PRECISION, COMPLEX, LOGICAL)."""
    pass


@dataclass
class CharacterType(FortranType):
    """CHARACTER type.

    The CHARACTER length is stored in the inherited ``length`` field.
    ``base`` is always ``"CHARACTER"``.
    """
    pass


@dataclass
class ArrayType(FortranType):
    """Array type wrapping an element type with dimensions.

    ``element_type`` records the element's full type (scalar, character,
    derived, or nested array).  The inherited ``dimensions`` holds the
    shape, and ``is_array`` is always True.
    """
    element_type: FortranType = field(default_factory=FortranType)

    def __post_init__(self) -> None:
        self.is_array = True


@dataclass
class DerivedType(FortranType):
    """TYPE(name) or STRUCTURE derived type.

    ``members`` holds the field-level type map (name -> FortranType).
    """
    members: dict = field(default_factory=dict)


# ── Statements ─────────────────────────────────────────────────────

@dataclass
class Declaration(ASTNode):
    """Variable/type declaration."""
    var_type: str = ""       # INTEGER, REAL, DOUBLE PRECISION, COMPLEX, LOGICAL, CHARACTER, TYPE(name)
    kind: int = 0            # KIND value (0 = default)
    kind_name: str = ""      # KIND selector symbol when the kind could not be
                             # resolved at parse time (e.g. a USE-imported
                             # PARAMETER named constant like REAL(DOUBLE)).
    # The INQUIRY ``kind_name`` is the operand of, when the selector named one:
    # "KIND" for ``type(KIND(x))`` (x's declared kind answers), "LEN" for
    # ``type(LEN(x))`` (x's LENGTH answers).  Empty for a bare symbolic
    # selector, whose own KIND is the answer.  Without it the two inquiries are
    # indistinguishable, and ``integer(len(z))`` was answered with z's KIND.
    kind_inquiry: str = ""
    # The KIND selector as ONE unresolved expression, when the selector is an
    # arithmetic expression over names the parser cannot fold
    # (``integer(len(z)+1)``).  ``kind_name`` cannot carry it: that field
    # states "the symbol whose declared kind answers this", and an expression
    # is not a symbol — recording only the inner name would answer the whole
    # selector from that name alone (measured: gap_dg_associate_49).
    kind_expr: Any = None
    length: int = 0          # CHARACTER length
    length_name: str = ""    # CHARACTER length specifier symbol when the length
                             # cannot be folded at parse time (a USE-imported
                             # named constant, or the target of a LEN() inquiry).
                             # Resolved by CharLenResolutionPass, mirroring
                             # ``kind_name``.
    length_inquiry: bool = False  # True when the length is ``LEN(<length_name>)``
                             # (the CHARACTER length of *length_name*), False when
                             # *length_name* is an integer named constant.
    length_expr: Any = None  # unresolved CHARACTER length specification expression
                             # (a BinaryOp/UnaryOp tree over literals and named
                             # constants, e.g. ``10*JCARD_LEN``) that could not be
                             # folded at parse time.  Resolved by
                             # CharLenResolutionPass, mirroring ``length_name``.
    length_deferred: bool = False  # True for CHARACTER(LEN=:) — the length type
                             # parameter is deferred (allocatable/pointer); the
                             # length is set at ALLOCATE(CHARACTER(LEN=expr)).
    length_specified: bool = False  # True when the declaration wrote a LEN
                             # suffix at all (``(LEN=n)`` / ``(n)`` / ``*n``).
                             # It is what makes ``length == 0`` unambiguous:
                             # a bare ``CHARACTER`` also records 0 there and
                             # means the default LEN of 1 (F2018 7.4.4.2),
                             # while ``CHARACTER(LEN=0)`` means zero.  See
                             # FortranType.length_specified.
    is_polymorphic: bool = False  # Declared CLASS(t) rather than TYPE(t): the
                             # entity is polymorphic (F2018 R702).  The
                             # declared type is normalized to TYPE(t), but a
                             # polymorphic DUMMY crosses the ABI as the
                             # compiler's {data, type_info} descriptor, so the
                             # property must survive the normalization.
    variables: list = field(default_factory=list)  # list of VariableInfo
    attributes: list = field(default_factory=list)  # INTENT, OPTIONAL, SAVE, ALLOCATABLE, POINTER, TARGET, etc.
    common_name: str = ""    # if in COMMON block
    dimension: list = field(default_factory=list)  # dimension bounds
    implicit_rules: dict = field(default_factory=dict)  # IMPLICIT rules: {first_letter: (type, kind)}
    fortran_type: Any = None  # Optional[FortranType] — structured type (currently unused by codegen)

    def __post_init__(self) -> None:
        self.node_type = NodeType.DECLARATION


@dataclass
class VariableInfo:
    """Information about a declared variable."""
    name: str = ""
    dimension: list = field(default_factory=list)
    initial_value: Any = None
    char_len: int = 0  # CHARACTER length, per-variable (0 = use declaration's length)
    fortran_type: Any = None  # Optional[FortranType] — structured type (currently unused by codegen)


@dataclass
class Assignment(ASTNode):
    target: Any = None       # ASTNode for the target (Identifier, ArrayRef)
    value: Any = None        # ASTNode for the value expression
    is_assign_stmt: bool = False  # True if from Fortran ASSIGN (assigned GOTO label)

    def __post_init__(self) -> None:
        self.node_type = NodeType.ASSIGNMENT


@dataclass
class CppDirective(ASTNode):
    """A C preprocessor directive line inherited verbatim into the C++.

    The lexer captures the whole line (``#ifdef F2C_TEST_MACRO``, ``#else``,
    ``#endif``, ...) and the lowering emits it unchanged, so the C++ compiler
    performs the same conditional compilation as the Fortran build.
    """
    text: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.CPP_DIRECTIVE


@dataclass
class OmpDirective(ASTNode):
    """An OpenMP sentinelled directive (F2018 6.2), carried as a statement.

    ``!$omp`` / ``c$omp`` / ``*$omp`` make the rest of the line a DIRECTIVE,
    not a comment, so reading the line as commentary deletes a parallelism
    requirement the source stated — silently, because the program still
    compiles and runs.  ``payload`` is the directive text with the sentinel
    removed and any continuations joined; lowering translates it to the C
    pragma's spelling.
    """
    payload: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.OMP_DIRECTIVE


@dataclass
class PointerAssignment(ASTNode):
    """Fortran => pointer assignment."""
    target: Any = None       # pointer variable (Identifier)
    value: Any = None        # target variable (Identifier)

    def __post_init__(self) -> None:
        self.node_type = NodeType.ASSIGNMENT  # reuse ASSIGNMENT type for codegen dispatch
@dataclass
class Call(ASTNode):
    name: str = ""
    args: list = field(default_factory=list)
    alternate_return_labels: list = field(default_factory=list)  # * label indices
    is_intrinsic: bool = False
    # Fortran keyword arguments: a list of (local_name, arg_index) pairs, where
    # arg_index indexes ``args``.  ``CALL SHOW(1, C=3, B=2)`` records
    # [("c", 1), ("b", 2)].  The keyword is resolved against the CALLEE's
    # dummy names at lowering, where the callee's parameter list is known —
    # the parser has no way to know them (round-25 audit, F5).  Empty for a
    # purely positional call, which is the overwhelmingly common case.
    keyword_args: list = field(default_factory=list)
    # F2018 R1521 ``procedure-designator -> ... | data-ref % binding-name``:
    # the CALLed procedure may be a derived type's procedure-pointer
    # component (``CALL test%test(error)``).  ``called_via`` then holds the
    # data-ref (an Identifier / ArrayRef / MemberAccess tree) and ``name``
    # holds the trailing component name; without it the statement parsed as
    # ``CALL test`` — no arguments at all.
    called_via: Any = None
    # Indices into ``args`` of actual arguments that were written as a
    # PARENTHESIZED group (``CALL foo((x), x)``).  Parentheses around a
    # designator make it an expression, not a variable (F2018 R1520), so the
    # actual has no definable storage: its value is copied to a temporary
    # across the call and the callee's writes never reach the source object.
    # The fact cannot be recovered downstream — the expression parser drops
    # the parentheses — so it is recorded where they are still visible.
    paren_args: list = field(default_factory=list)
    # Indices into ``args`` written as ``%VAL(expr)`` — the legacy DEC/Intel
    # vendor extension that passes the VALUE by value instead of by
    # reference, whatever the callee declares.  Recorded as an INDEX because
    # it is a property of the ARGUMENT SLOT, not of the expression: the
    # expression is the ordinary one inside the parentheses.
    by_val_args: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.CALL


@dataclass
class IfBlock(ASTNode):
    condition: Any = None
    then_body: list = field(default_factory=list)
    else_if_blocks: list = field(default_factory=list)  # list of (condition, body) tuples
    else_body: list = field(default_factory=list)
    endif_label: int = 0   # label on END IF statement
    construct_name: str = ""  # F90 construct name: "outer" in "outer: if (...) then"

    def __post_init__(self) -> None:
        self.node_type = NodeType.IF_BLOCK


@dataclass
class BlockConstruct(ASTNode):
    """Fortran BLOCK ... END BLOCK construct (F2008 8.1.4).

    Introduces a block-scoped execution section.  ALForce has no block
    scoping, so the inner statements (declarations and executable code)
    are flattened into the enclosing body by the AST→HIR bridge; the node
    exists so BLOCK keeps the ordinary "one statement → one AST node"
    contract of ``parse_statement`` (a bare list return silently dropped
    BLOCK bodies inside IF/DO/WHERE/SELECT/FORALL collectors).
    """
    name: str = ""            # optional construct name (F2008: [name:] BLOCK)
    body: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.BLOCK_CONSTRUCT


@dataclass
class Association:
    """One ``name => selector`` binding of an ASSOCIATE construct.

    ``target`` is the selector expression node; the AST→HIR bridge binds
    ``name`` to it so references to the associate name resolve through it.

    ``selector_parenthesized`` records whether the selector was written as a
    PARENTHESIZED group (``associate (q => (p))``).  That is not cosmetic: a
    selector that is a DESIGNATOR makes the associate name a variable
    designated by it, while a selector that is any other expression makes the
    name a VALUE, and an array value has the default lower bound 1 (F2018
    11.1.3 + 9.7.1.1).  ``(p)`` on a pointer array ``p`` therefore has ``p``'s
    extent with a 1 lower bound, so ``LBOUND`` of the associate name is 1
    where ``p``'s own is whatever it was allocated with.  The fact cannot be
    recovered downstream — the expression parser drops the parentheses (the
    same rule ``Call.paren_args`` states for actuals) — so it is recorded
    where they are still visible.
    """
    name: str = ""
    target: Any = None
    selector_parenthesized: bool = False


@dataclass
class AssociateConstruct(ASTNode):
    """Fortran ASSOCIATE ... END ASSOCIATE construct (F2003 8.1.3).

    ``associate (name => selector [, name => selector]...)`` gives each
    selector a NAME that denotes it inside the block.  Like BLOCK, the
    construct has no separate scoping in ALForce, so the AST→HIR bridge
    expands ``body`` into the enclosing body — but first it binds every
    associate name to its selector, because the name is a symbol whose
    meaning is the selector, not a fresh variable.
    """
    name: str = ""            # optional construct name ([name:] ASSOCIATE)
    associations: list = field(default_factory=list)  # List[Association]
    body: list = field(default_factory=list)
    # Label on END ASSOCIATE.  The construct's terminating statement may be a
    # GOTO target (F2018 11.1.6.6), which means "just after the construct".
    end_label: int = 0

    def __post_init__(self) -> None:
        self.node_type = NodeType.ASSOCIATE_CONSTRUCT


@dataclass
class DoLoop(ASTNode):
    var_name: str = ""
    start: Any = None
    end: Any = None
    step: Any = None
    body: list = field(default_factory=list)
    label: int = 0          # terminal label (DO 55 I=1,N — label-terminated)
    stmt_label: int = 0     # label ON the DO statement (55 DO I=1,N — GOTO target)
    is_do_while: bool = False
    while_condition: Any = None
    construct_name: str = ""  # F90 construct name: "outer" in "outer: do i=1,5"
    concurrent_controls: list = field(default_factory=list)
    concurrent_mask: Any = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.DO_LOOP


@dataclass
class Goto(ASTNode):
    target_label: int = 0
    is_assigned: bool = False
    label_variable: str = ""
    allowed_labels: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.GOTO


@dataclass
class ComputedGoto(ASTNode):
    labels: list = field(default_factory=list)
    expression: Any = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.COMPUTED_GOTO


@dataclass
class ArithmeticIf(ASTNode):
    expression: Any = None
    neg_label: int = 0
    zero_label: int = 0
    pos_label: int = 0

    def __post_init__(self) -> None:
        self.node_type = NodeType.ARITHMETIC_IF


@dataclass
class Return(ASTNode):
    alternate_index: int = 0  # 0 = normal return, 1+ = alternate return
    alternate_var: str = ""   # variable name for runtime alternate return (e.g., 'return a')

    def __post_init__(self) -> None:
        self.node_type = NodeType.RETURN


@dataclass
class Stop(ASTNode):
    #: A LITERAL stop-code, when the source wrote one (``stop 3``, ``stop 'x'``).
    message: str = ""
    #: The stop-code as a PARSED EXPRESSION.  F2018 R1162 admits a
    #: scalar-int-expr or a scalar-default-char-expr, so ``stop 1 + off`` is as
    #: valid as ``stop 8`` — keeping only a literal silently dropped the
    #: arithmetic and emitted ``STOP 1`` (measured: gap_dg_finalize_38's
    #: ``stop 1 + off``, whose exit code must distinguish six assertion sites).
    code_expr: Any = None
    #: ``ERROR STOP`` (F2018 R1163) rather than plain ``STOP``: prints
    #: ``ERROR STOP ...`` and ABORTS (SIGABRT) instead of exiting with the code.
    #: The parser records the distinction in the statement frame; it was
    #: dropped here, so ``error stop 'msg'`` lowered to ``f2c::stop`` — which
    #: also failed to compile for an ``fstring_view`` message.
    is_error_stop: bool = False

    def __post_init__(self) -> None:
        self.node_type = NodeType.STOP


@dataclass
class IoStatement(ASTNode):
    io_type: str = ""  # READ, WRITE, PRINT, OPEN, CLOSE, etc.
    unit: Any = None
    fmt: str = ""
    fmt_label: int = 0
    fmt_expr: Any = None  # FunctionCall expression when format is a function call
    io_list: list = field(default_factory=list)
    internal_file: Any = None  # for internal WRITE: write(char_var, fmt) items
    # Specifiers
    end_label: int = 0
    err_label: int = 0
    iostat_var: Any = ""
    iomsg_var: Any = ""  # IOMSG= CHARACTER target (F2018 R1213)
    # Non-advancing input: EOR= is a statement label and SIZE= an INTEGER
    # output variable (F2018 R1213).  size_out_var is NOT the INQUIRE query
    # ``size_var`` — one name must not mean an output in one statement and a
    # query in another.
    eor_label: int = 0
    size_out_var: Any = ""
    rec: Any = None
    pos: Any = None  # stream I/O position (POS=)
    file: str = ""
    status: Any = ""  # string literal, or Identifier dict for a variable reference
    access: str = ""
    form: str = ""
    recl: Any = None
    blank: str = ""
    position: str = ""
    action: str = ""
    delim: str = ""
    sign: str = ""
    decimal: str = ""
    pad: str = ""
    advance: str = ""
    nml_group: str = ""
    # INQUIRE-specific specifiers
    exist_var: Any = None  # variable for INQUIRE(..., EXIST=var)
    opened_var: Any = None  # variable for INQUIRE(..., OPENED=var)
    name_var: Any = None  # variable/string for INQUIRE(..., NAME=var)
    named_var: Any = None  # variable for INQUIRE(..., NAMED=var)
    sequential_var: Any = None  # variable for INQUIRE(..., SEQUENTIAL=var)
    direct_var: Any = None  # variable for INQUIRE(..., DIRECT=var)
    number_var: Any = None  # variable for INQUIRE(..., NUMBER=var)
    access_var: Any = None  # variable for INQUIRE(..., ACCESS=var)
    blank_var: Any = None  # variable for INQUIRE(..., BLANK=var)
    recl_var: Any = None  # variable for INQUIRE(..., RECL=var)
    nextrec_var: Any = None  # variable for INQUIRE(..., NEXTREC=var)
    formatted_var: Any = None  # variable for INQUIRE(..., FORMATTED=var)
    form_var: Any = None  # variable for INQUIRE(..., FORM=var)
    # The remaining INQUIRE result specifiers.  These were set dynamically by
    # the parser (``setattr(io, "pos_var", ...)``) and read back with
    # ``getattr(node, "pos_var", None)``, so they worked but were invisible
    # to ``dataclasses.fields()``.  A vocabulary that is only half declared
    # cannot be checked for completeness, and that is exactly how four
    # hand-written copies of it drifted apart (round-27 findings 1 and 4;
    # see src/io_specifiers.py).  Declared here so the node itself is the
    # complete authority a guard can derive from.
    pos_var: Any = None  # INQUIRE(..., POS=var) — INTEGER query
    size_var: Any = None  # INQUIRE(..., SIZE=var) — INTEGER query
    action_var: Any = None  # INQUIRE(..., ACTION=var) — CHARACTER query
    position_var: Any = None  # INQUIRE(..., POSITION=var) — CHARACTER query
    delim_var: Any = None  # INQUIRE(..., DELIM=var) — CHARACTER query
    pad_var: Any = None  # INQUIRE(..., PAD=var) — CHARACTER query
    unformatted_var: Any = None  # INQUIRE(..., UNFORMATTED=var) — CHARACTER
    stream_var: Any = None  # INQUIRE(..., STREAM=var) — CHARACTER query
    iolength_expr: Any = None  # IOLENGTH(io-list) — INTEGER result expression
    # OPEN(NEWUNIT=var) — scalar-int-variable output specifier (F2018 R904,
    # 12.5.6.12). Holds the variable name for a plain identifier or the
    # serialized expression dict for a designator (e.g. ``handle%unit``).
    newunit_var: Any = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.WRITE  # default, overridden by io_type


@dataclass
class Format(ASTNode):
    label: int = 0
    format_string: str = ""
    items: list = field(default_factory=list)
    # Fixed-format padding: list of STRING_LIT token values (before joining).
    # Used by code generation to insert column-72 spaces for gfortran builds.
    _string_lits: Optional[list[str]] = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.FORMAT


@dataclass
class DataStmt(ASTNode):
    """DATA statement for static initialization."""
    targets: list = field(default_factory=list)  # variable/array names
    values: list = field(default_factory=list)    # initialization values
    groups: list = field(default_factory=list)  # (n_targets, n_values) per /.../ group
    target_groups: list = field(default_factory=list)  # targets per group (backward compat)
    value_groups: list = field(default_factory=list)   # values per group

    def __post_init__(self) -> None:
        self.node_type = NodeType.DATA


@dataclass
class SelectCase(ASTNode):
    expression: Any = None
    cases: list = field(default_factory=list)  # list of (case_expr, body)
    default_body: list = field(default_factory=list)
    # Label on END SELECT.  The construct's terminating statement may be a
    # GOTO target (F2018 11.1.6.2), which means "just after the construct" —
    # the same fact ``IfBlock.endif_label`` records for END IF.
    end_label: int = 0

    def __post_init__(self) -> None:
        self.node_type = NodeType.SELECT_CASE


@dataclass
class SelectType(ASTNode):
    """SELECT TYPE / SELECT RANK construct (F2018 11.1.3).

    ``selector`` is the selector expression; ``name`` is its associate name
    (the name written before ``=>``, or the selector's own name when none is
    written).  ``branches`` holds ``{"guard": {...}, "body": [...]}`` entries:
    the guard is ``{"kind": "type_is"|"class_is"|"rank", "spec": <text>,
    "rank": <int or -1>, "is_default": bool}``.  ``default_body`` is the
    ``CLASS DEFAULT`` / ``RANK DEFAULT`` branch.
    """
    selector: Any = None
    name: str = ""
    branches: list = field(default_factory=list)
    default_body: list = field(default_factory=list)
    is_rank: bool = False

    def __post_init__(self) -> None:
        self.node_type = NodeType.SELECT_TYPE


@dataclass
class WhereConstruct(ASTNode):
    mask_expr: Any = None
    body: list = field(default_factory=list)
    elsewhere_body: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.WHERE


@dataclass
class ForallConstruct(ASTNode):
    indices: list = field(default_factory=list)  # list of (var, start, end, step)
    mask: Any = None
    body: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.FORALL


@dataclass
class Allocate(ASTNode):
    """ALLOCATE statement (F2018 R927).

    ``allocations`` holds the allocation-list; ``stat_var``/``source``/``mold``
    hold the R928 ``alloc-opt-list``, which is a SIBLING of that list — they
    are statement-level for the same reason ``stat_var`` always was.
    ``source`` is the ``SOURCE=`` expression (the allocation object's shape AND
    its initial values); ``mold`` is the ``MOLD=`` expression (shape and type
    parameters only — no values are copied); ``errmsg`` is the ``ERRMSG=``
    character variable (R928), which receives the error-condition message
    when the statement fails (F2018 9.7.1.1).
    """
    allocations: list = field(default_factory=list)  # list of {"name": var_name, "shape": [exprs]}
    stat_var: str = ""  # STAT= variable name
    source: Any = None  # SOURCE= expression (R928), or None
    mold: Any = None    # MOLD= expression (R928), or None
    errmsg: Any = None  # ERRMSG= character variable (R928), or None

    def __post_init__(self) -> None:
        self.node_type = NodeType.ALLOCATE


@dataclass
class Deallocate(ASTNode):
    """DEALLOCATE statement."""
    # list of {"name": var_name, "shape": [exprs], "target": expr_or_None} —
    # structured like Allocate.allocations so a member-chain target with an
    # outer subscript (``P(1)%A``) survives parsing instead of being
    # flattened to the bare name.
    allocations: list = field(default_factory=list)
    stat_var: str = ""
    errmsg: Any = None  # ERRMSG= character variable (R928), or None

    def __post_init__(self) -> None:
        self.node_type = NodeType.DEALLOCATE


@dataclass
class NullifyStmt(ASTNode):
    """NULLIFY statement (disassociate pointer).

    ``targets`` holds one pointer-object DESIGNATOR per element (F2018
    R939/R940: ``variable-name | structure-component``), parsed by the
    ordinary data-ref path — so a component (``h%q``) or a subscripted chain
    (``x%arr(i)%p``) survives, instead of a bare-name list.
    """
    targets: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.NULLIFY


@dataclass
class ArrayConstructor(ASTNode):
    """Array constructor: (/1, 2, 3, 4, 5/)."""
    values: list = field(default_factory=list)
    # F2018 R770 ``[type-spec ::] ac-value-list``: the type-spec states the
    # element type the values are converted to, so it — not the values — is
    # what names the constructor's element type when it is present.
    type_spec: Optional[ASTNode] = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.LITERAL  # treat as literal expression



@dataclass
class ImpliedDo(ASTNode):
    """Implied-DO: (expr, i=1,10) or (expr, i=1,10,2)."""
    body: Any = None         # expression to repeat
    var: str = ""            # loop variable
    start: Any = None        # start value
    end: Any = None          # end value
    step: Any = None         # step (default 1)

    def __post_init__(self) -> None:
        self.node_type = NodeType.ARRAY_REF  # reuse existing type


@dataclass
class UseStmt(ASTNode):
    """USE statement for module import, with optional ONLY: clause and rename pairs."""
    module_name: str = ""
    only_flag: bool = False      # True if ONLY: clause present
    rename_pairs: list = field(default_factory=list)  # [(local_name, original_name), ...]
    module_nature: str = ""      # "", "INTRINSIC", or "NON_INTRINSIC"

    def __post_init__(self) -> None:
        self.node_type = NodeType.USE


@dataclass
class AccessibilityStmt(ASTNode):
    """Module PUBLIC/PRIVATE accessibility statement (bare or with entity list)."""
    access: str = ""             # "PUBLIC" or "PRIVATE"
    names: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.ACCESSIBILITY_STMT


@dataclass
class ImportStmt(ASTNode):
    """F2018 8.8 IMPORT statement (ALL, ADD, ONLY, NONE)."""
    mode: str = "ALL"            # "ALL", "ADD", "ONLY", or "NONE"
    names: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.IMPORT_STMT


# ── Expressions ────────────────────────────────────────────────────

@dataclass
class BinaryOp(ASTNode):
    op: str = ""    # + - * / ** .EQ. .NE. .LT. .LE. .GT. .GE. .AND. .OR. .EQV. .NEQV. //
    left: Any = None
    right: Any = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.BINARY_OP


@dataclass
class UnaryOp(ASTNode):
    op: str = ""    # - .NOT.
    operand: Any = None

    def __post_init__(self) -> None:
        self.node_type = NodeType.UNARY_OP


@dataclass
class Literal(ASTNode):
    value: Any = None
    lit_type: str = ""  # INTEGER, REAL, DOUBLE, COMPLEX, LOGICAL, CHARACTER, HOLLERITH, HEX
    raw: str = ""       # Original source form (e.g., "0xFFFF" for BOZ hex literals)
    kind: int = 0       # Fortran KIND type-param suffix (``2_8`` → 8); 0 = default
    # A kind suffix naming a PARAMETER the parsing unit cannot see yet (a
    # USE-imported one) — carried so a later pass can resolve it by value.
    # ``kind`` above is the RESOLVED value; this is set only when it is not
    # resolvable here.
    kind_name: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.LITERAL


@dataclass
class Identifier(ASTNode):
    name: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.IDENTIFIER


@dataclass
class ArrayRef(ASTNode):
    name: str = ""
    indices: list = field(default_factory=list)  # list of index expressions

    def __post_init__(self) -> None:
        self.node_type = NodeType.ARRAY_REF


@dataclass
class SubstringRef(ASTNode):
    """Character substring: var(start:end) or arr(i)(start:end)."""
    target: Any = None  # Identifier or ArrayRef
    start: Any = None   # lower bound expression (1-based, inclusive)
    end: Any = None     # upper bound expression (1-based, inclusive)

    def __post_init__(self) -> None:
        self.node_type = NodeType.ARRAY_REF  # reuse existing type


@dataclass
class MemberAccess(ASTNode):
    """Fortran % member access: target%member"""
    target: Any = None
    member: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.MEMBER_ACCESS


@dataclass
class FunctionCall(ASTNode):
    name: str = ""
    args: list = field(default_factory=list)
    is_intrinsic: bool = False
    # Fortran keyword arguments of an EXPRESSION-form call — a function
    # reference written ``f(dummy=value)`` (F2018 R1520 ``actual-arg-spec``),
    # as ``(dummy_name_lower, arg_index)`` pairs indexed into ``args``.  Same
    # shape and same rule as ``Call.keyword_args`` for the statement form
    # (F2018 15.5.2.4: an actual written ``dummy=value`` binds to the dummy it
    # NAMES).  Without it the parser left the association inside a
    # ``BinaryOp("=")`` — so the actual count was silently halved and a
    # generic reference the actuals must resolve stayed untyped
    # (``gap_generic_function_keyword_actual``).
    keyword_args: list = field(default_factory=list)
    # See ``Call.paren_args``: the actuals written as a parenthesized group,
    # which are expressions (temporary copy) rather than designators.
    paren_args: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.FUNCTION_CALL


# ── Derived Type Support ──────────────────────────────────────────

@dataclass
class TypeMember:
    """Information about a member of a derived type (TYPE block)."""
    name: str = ""
    var_type: str = ""       # INTEGER, REAL, etc.
    kind: int = 0
    kind_name: str = ""      # KIND selector symbol when the kind could not be
                             # resolved at parse time (e.g. a USE-imported
                             # PARAMETER named constant like REAL(DOUBLE)).
                             # Mirrors ``Declaration.kind_name``; resolved by
                             # KindResolutionPass / ModuleUsePass before the
                             # member is mapped to a CppStructMember.
    char_len: int = 0        # CHARACTER length (0 = unresolved/absent).
    length_name: str = ""    # CHARACTER length specifier symbol when the length
                             # cannot be folded at parse time (a USE-imported
                             # named constant, or the target of a LEN() inquiry).
                             # Mirrors ``Declaration.length_name``; resolved by
                             # CharLenResolutionPass / ModuleUsePass before the
                             # member is mapped to a CppStructMember.
    length_inquiry: bool = False  # True when the length is ``LEN(<length_name>)``
                             # (the CHARACTER length of *length_name*), False when
                             # *length_name* is an integer named constant.
    length_expr: Any = None  # unresolved CHARACTER length specification expression
                             # (an AST expression node), mirroring
                             # ``Declaration.length_expr``.
    dimension: list = field(default_factory=list)
    initial_value: Any = None
    is_pointer: bool = False
    is_allocatable: bool = False
    # Declared ``CLASS(t)`` (F2018 R702): the component is polymorphic.  The
    # type NAME is normalized to the equivalent ``TYPE(t)`` (the declared type
    # is the same either way), so this flag is the only place the polymorphism
    # survives — see ``HirStructureMember.is_polymorphic``.
    is_polymorphic: bool = False
    # Procedure-pointer component (F2018 R741) declared NOPASS.  Only
    # meaningful when *var_type* is ``PROCEDURE(iface)``: absent the spec, the
    # interface's FIRST dummy is the passed-object dummy (F2018 7.5.1.1), so a
    # call through the component passes the object as its first actual
    # argument.  NOPASS says it does not.
    nopass: bool = False
    # ``PASS(arg-name)`` (F2018 R742 pass-arg-spec) on a procedure-pointer
    # component: WHICH dummy of the interface receives the object.  Absent
    # the spec the first dummy does; naming another (``PASS(x)`` on
    # ``subroutine obp(w, x)``) makes it THAT one, and a call that always
    # injects the object first shifts every written actual one slot left
    # (gap_dg_proc_ptr_comp_pass_3).
    pass_arg: str = ""


@dataclass
class TypeBoundProcedure:
    """A TYPE block's ``CONTAINS`` binding — F2018 R446 (type-bound
    procedure binding) or R450 (generic binding).

    ``name`` is the binding name (how callers write ``obj%name``); ``target``
    is the procedure it is bound to (``procedure :: name => target``), and
    defaults to ``name`` when the ``=>`` clause is absent.  ``nopass`` is set
    for a NOPASS binding (R447 pass-arg-spec): the passed-object dummy is
    then NOT the target's first dummy, so a call must not inject the object.
    ``pass_arg`` is the ``PASS(arg-name)`` spec's own name: the dummy of the
    target that IS the passed object, wherever it sits (F2018 R447).  Empty
    means the spec was omitted — the target's FIRST dummy is the default —
    and it is the one authority every layer that strips, offsets or inserts
    that slot reads (``hir.call_args.passed_object_dummy``).
    A binding declared as an OPERATOR keeps the operator's own spelling as its
    ``name`` (``generic :: operator(.in.) => s`` records ``"operator(.in.)"``),
    because that IS the name a reference writes.

    A generic binding (``generic :: name => a, b``) has no single target; it
    is recorded with an empty ``target`` and its specific binding names in
    ``generics``, which the resolution layer uses to report rather than
    guess.  A GENERIC carries no pass-arg-spec of its own (F2018 R450): the
    spec belongs to each specific binding.
    """
    name: str = ""
    target: str = ""
    nopass: bool = False
    pass_arg: str = ""
    generics: list = field(default_factory=list)
    #: ``DEFERRED`` (R446): the binding names an INTERFACE, not a procedure
    #: of this code.  A defined-I/O generic whose specific is deferred has
    #: no procedure this build could call (F2018 12.6.4.8.3).
    deferred: bool = False
    #: ``NON_OVERRIDABLE`` (R446 binding-attr): the binding may NOT be
    #: overridden by an extension, so a reference through it always reaches
    #: THIS declaration's procedure and needs no dynamic dispatch.  It is the
    #: one attribute that suppresses the run-time lookup F2018 15.5.2.4
    #: otherwise requires, which is why it must be recorded rather than
    #: dropped: without it every ``class(t)`` binding call was resolved
    #: statically and a child's override was never reached (measured:
    #: gap_dg_typebound_proc_35's ``C2_square``).
    non_overridable: bool = False
    #: ``procedure (iface-name) :: binding`` (R446): the interface-name names
    #: the binding's procedure when there is no ``=> target`` — in particular
    #: for a DEFERRED binding, whose implementing procedure is chosen at run
    #: time and therefore does not exist in this code's call table.  The
    #: interface statement is then the ONLY declaration of that procedure's
    #: result type and dummies (F2018 15.4.3.2), so it is recorded here rather
    #: than discarded.
    iface: str = ""
    #: ``FINAL :: s1, s2`` (F2018 R454): marks a finalizer entry emitted inside
    #: a guarded CONTAINS segment so its guard survives into ``DeclarationCollect``.
    is_final: bool = False


@dataclass
class TypeDeclaration(ASTNode):
    """Fortran derived type definition: TYPE :: name ... END TYPE"""
    name: str = ""
    members: list = field(default_factory=list)  # list of TypeMember
    is_sequence: bool = False
    # Type-bound procedure bindings declared in the type's CONTAINS block
    # (list of TypeBoundProcedure).  Without them a call ``obj%binding(...)``
    # has no declaration to resolve against at all.
    bindings: list = field(default_factory=list)
    # FINAL procedure names declared in the type's CONTAINS block
    # (``final :: s1, s2``, F2018 R454), lowercased, in declaration order.
    # The subroutines are INVOKED — not called by name — when an object of
    # this type is finalized (F2018 7.5.3.2 / 9.7.3.2), so they are not
    # bindings: they have no ``%name`` a reference could write.
    finals: list = field(default_factory=list)
    # EXTENDS(parent) — the parent type's name (lower case, empty when the
    # type has none).  A derived type EXTENDS another in F2018 7.5.1: the
    # child object CONTAINS the parent component, and every component of the
    # parent is a component of the child (the part reference ``child%pcomp``
    # resolves up the chain).  Recorded from the type statement's
    # type-attr-spec-list, which is where the standard puts it.
    extends: str = ""
    #: The type's ACCESS SPEC as written in its own type statement —
    #: ``"public"`` / ``"private"`` / ``""`` (absent).  F2018 8.4.1.2 makes an
    #: ``access-spec`` in the type declaration the entity's access attribute,
    #: and for a type in a module whose bare ``private`` sets the default it
    #: is the ONLY statement of that fact: the name never enters the module's
    #: ``public ::`` list, so a visibility reader that consulted only that
    #: list treated a public type as private (and dropped the generic
    #: INTERFACE carrying the type's name with it).
    access: str = ""

    def __post_init__(self) -> None:
        self.node_type = NodeType.TYPE_DECLARATION


@dataclass
class StructureDeclaration(ASTNode):
    """DEC STRUCTURE definition: STRUCTURE /name/ ... END STRUCTURE"""
    name: str = ""
    members: list = field(default_factory=list)  # list of TypeMember

    def __post_init__(self) -> None:
        self.node_type = NodeType.STRUCTURE_DECLARATION


@dataclass
class InterfaceBlock(ASTNode):
    """Fortran INTERFACE block: INTERFACE [name] ... END INTERFACE"""
    name: str = ""
    is_abstract: bool = False
    procedures: list = field(default_factory=list)  # list of specific procedure names
    # The subset named by a ``module procedure`` statement: module procedures
    # of the module declaring the block (F2018 R1507).  A specific named by
    # an interface BODY instead is an EXTERNAL procedure the block declares.
    module_procedures: list = field(default_factory=list)
    bind_c_names: dict = field(default_factory=dict)  # proc_name → C symbol (BIND(C, NAME=...))
    # proc_name → Fortran result type of a TYPE-PREFIXED interface function
    # (``LOGICAL FUNCTION SELECT_PROC_TYPE(...)`` → "LOGICAL").  That prefix
    # is the only statement of the dummy procedure's result type, so a
    # ``PROCEDURE(SELECT_PROC_TYPE) :: SELECT`` declaration resolves through
    # it.  A bare ``FUNCTION F(...)`` declares its type inside the body and
    # is absent here.
    proc_return_types: dict = field(default_factory=dict)
    # proc_name → the FUNCTION's RESULT variable name (``RESULT(bar)``, lower-
    # cased; absent when the head writes no RESULT clause).  The interface
    # body is the procedure's declaration (F2018 15.4.3.2), so this is the
    # only statement of the name a separate module procedure's body assigns
    # to reach the function result.
    proc_result_names: dict = field(default_factory=dict)
    # proc_name → {dummy name → declared type text} (``CLASS(*)``,
    # ``INTEGER``, ``TYPE(t)``).  An interface body IS the declared procedure
    # (F2018 15.4.3.2), so a call THROUGH a ``PROCEDURE(iface)`` dummy takes
    # each actual's ABI from here — the same rule a declared callee's dummy
    # list states for a direct call.
    proc_param_types: dict = field(default_factory=dict)
    # proc_name → {dummy name → rank} from the same entity declarations (a
    # ``class(*)`` dummy's rank decides whether the call site builds a scalar
    # or an array descriptor).
    proc_param_ranks: dict = field(default_factory=dict)
    # proc_name → {dummy name → CHARACTER length}: -1 assumed (``len=*``),
    # -2 deferred (``len=:``), N a fixed length, 0 not a CHARACTER.  The
    # length is a type parameter of the DUMMY's declaration (F2018 15.4.3.2),
    # so a body reconstructed from this interface — a separate module
    # procedure writes no declaration of its own — must take it from here or
    # every CHARACTER dummy becomes one byte wide.
    proc_param_lengths: dict = field(default_factory=dict)
    # proc_name → {dummy name → dimension spec list}: the SHAPE as the
    # interface body wrote it (``":"`` assumed, an int, or a symbolic bound).
    # The rank alone loses ``a(3:)``'s lower bound.
    proc_param_dims: dict = field(default_factory=dict)
    bind_c_params: dict = field(default_factory=dict)  # proc_name → [(param, cpp_type_str, is_value)]
    # proc_name → the C++ type its RESULT crosses as (``f2c_r8`` for a
    # ``real(c_double)`` result).  The result declaration lives in the
    # interface body, so this is where the true return type is captured.
    bind_c_result: dict = field(default_factory=dict)
    # USE statements recovered from abstract-interface procedure bodies.
    # MYSTRAN *_Interface.f90 files put every real dependency here (inside
    # ``INTERFACE SUBROUTINE ... USE ... END SUBROUTINE``); those USEs must
    # survive so the EDD dependency graph sees the consumer → producer edge
    # (BANDIT_MODULE / LINK0_Interface build-break) and the conversion keeps
    # the module's variables visible.
    uses: set = field(default_factory=set)  # set of lowercase module names
    # proc_name → the interface procedure's DUMMY declarations, in the
    # dummy-argument ORDER the head writes them: a list of
    # ``(dummy_name_lower, attributes)`` with *attributes* the declared
    # attribute words (``("POINTER", "INTENT")``).  An interface body is a
    # procedure's DECLARATION (F2018 15.4.3), so this is where its dummies'
    # attributes are written down — the only statement of them when the
    # procedure is reached through a ``PROCEDURE(iface) :: name`` dummy,
    # which is why an ABI decision keyed on the callee's own declaration
    # reads it (``hir.iface_dummies``).
    proc_params: dict = field(default_factory=dict)
    # proc_name → the NAME= constant expression AST of a BIND(C) interface body.
    bind_c_name_exprs: dict = field(default_factory=dict)
    # Interface blocks written INSIDE this block's procedure bodies, one level
    # per nested block: ``interface ... module subroutine s(x, f) ... interface
    # / function f(y) ... / end interface ...``.  Such a nested block is a
    # DECLARATION of the dummy procedure it names (F2018 15.4.3.2 — the
    # interface body IS the procedure's declaration), so it must survive as a
    # declaration the interface scans can find by the dummy's name; it is
    # therefore emitted as its own interface block beside this one.
    nested: list = field(default_factory=list)

    def __post_init__(self) -> None:
        self.node_type = NodeType.INTERFACE
