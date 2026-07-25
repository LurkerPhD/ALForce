"""
Fortran AST node definitions.

These define the Abstract Syntax Tree structure for both Fortran and C++
intermediate representations used throughout the pipeline.
"""

from dataclasses import dataclass, field
from typing import Any, Optional
from enum import Enum, auto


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

    def __post_init__(self):
        self.node_type = NodeType.PROGRAM


@dataclass
class Subroutine(ASTNode):
    name: str = ""
    params: list = field(default_factory=list)
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)
    entries: list = field(default_factory=list)
    alternate_returns: int = 0  # number of * alternate return labels
    is_recursive: bool = False
    is_elemental: bool = False
    save_vars: list = field(default_factory=list)
    body_pos: int = -1  # Index in parent body (for ENTRY points)

    def __post_init__(self):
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
    is_recursive: bool = False
    is_elemental: bool = False
    result_name: str = ""  # Name from RESULT(result_name) clause

    def __post_init__(self):
        self.node_type = NodeType.FUNCTION


@dataclass
class BlockData(ASTNode):
    name: str = ""  # empty for unnamed
    body: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.BLOCK_DATA


@dataclass
class Module(ASTNode):
    name: str = ""
    body: list = field(default_factory=list)
    contains: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.MODULE


class ScopeStack:
    """Stack of scopes for variable lookup.

    Each scope is a dict[str, str] mapping variable name → C++ type.
    Reads search through all scopes (innermost first).
    Writes go to the innermost (current) scope.
    """

    def __init__(self):
        self._scopes: list[dict[str, str]] = [{}]
        self._external: dict[str, str] = {}

    def enter(self):
        """Push a new scope."""
        self._scopes.append({})

    def exit(self):
        """Pop the current scope. Returns the popped scope."""
        return self._scopes.pop()

    @property
    def current(self) -> dict[str, str]:
        """The innermost (current) scope."""
        return self._scopes[-1]

    def get(self, name: str, default: str = "") -> str:
        """Look up name through all scopes, innermost first."""
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        return self._external.get(name, default)

    def __getitem__(self, name: str) -> str:
        """Look up name through all scopes, innermost first."""
        for scope in reversed(self._scopes):
            if name in scope:
                return scope[name]
        if name in self._external:
            return self._external[name]
        raise KeyError(name)

    def __setitem__(self, name: str, value: str):
        """Set in the current scope."""
        self.current[name] = value

    def __contains__(self, name: str) -> bool:
        """Check through all scopes."""
        for scope in self._scopes:
            if name in scope:
                return True
        return name in self._external

    def update(self, other: dict):
        """Update the current scope with entries from other dict."""
        self.current.update(other)

    def copy(self) -> dict[str, str]:
        """Return a merged view of all scopes plus externals (for save/restore)."""
        result = {}
        result.update(self._external)
        for scope in self._scopes:
            result.update(scope)
        return result

    def set_externals(self, ext: dict):
        """Load external (cross-file) variable types all at once."""
        self._external.update(ext)

    def set_external(self, name: str, value: str):
        """Set a name in the external (outermost) scope."""
        self._external[name] = value

    def items(self):
        """Return current scope items."""
        return self.current.items()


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
    is_array: bool = False
    dimensions: list = field(default_factory=list)

    def to_dict(self) -> dict:
        """Serialize to JSON-compatible dict."""
        d = {
            "base": self.base,
            "kind": self.kind,
            "length": self.length,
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
                  dimension: list = None) -> 'FortranType':
        """Create from legacy Declaration fields, returning the best subtype."""
        upper = var_type.upper()
        is_arr = bool(dimension)
        dims = list(dimension) if dimension else []
        if upper == "CHARACTER":
            return CharacterType(base="CHARACTER", length=length, is_array=is_arr, dimensions=dims)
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

    def __post_init__(self):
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
    length: int = 0          # CHARACTER length
    variables: list = field(default_factory=list)  # list of VariableInfo
    attributes: list = field(default_factory=list)  # INTENT, OPTIONAL, SAVE, ALLOCATABLE, POINTER, TARGET, etc.
    common_name: str = ""    # if in COMMON block
    dimension: list = field(default_factory=list)  # dimension bounds
    implicit_rules: dict = field(default_factory=dict)  # IMPLICIT rules: {first_letter: Fortran_type}
    fortran_type: Any = None  # Optional[FortranType] — structured type (currently unused by codegen)

    def __post_init__(self):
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

    def __post_init__(self):
        self.node_type = NodeType.ASSIGNMENT


@dataclass
class PointerAssignment(ASTNode):
    """Fortran => pointer assignment."""
    target: Any = None       # pointer variable (Identifier)
    value: Any = None        # target variable (Identifier)

    def __post_init__(self):
        self.node_type = NodeType.ASSIGNMENT  # reuse ASSIGNMENT type for codegen dispatch


@dataclass
class Call(ASTNode):
    name: str = ""
    args: list = field(default_factory=list)
    alternate_return_labels: list = field(default_factory=list)  # * label indices
    is_intrinsic: bool = False

    def __post_init__(self):
        self.node_type = NodeType.CALL


@dataclass
class IfBlock(ASTNode):
    condition: Any = None
    then_body: list = field(default_factory=list)
    else_if_blocks: list = field(default_factory=list)  # list of (condition, body) tuples
    else_body: list = field(default_factory=list)
    endif_label: int = 0   # label on END IF statement

    def __post_init__(self):
        self.node_type = NodeType.IF_BLOCK


@dataclass
class DoLoop(ASTNode):
    var_name: str = ""
    start: Any = None
    end: Any = None
    step: Any = None
    body: list = field(default_factory=list)
    label: int = 0
    is_do_while: bool = False
    while_condition: Any = None
    construct_name: str = ""  # F90 construct name: "outer" in "outer: do i=1,5"

    def __post_init__(self):
        self.node_type = NodeType.DO_LOOP


@dataclass
class Goto(ASTNode):
    target_label: int = 0
    is_assigned: bool = False
    label_variable: str = ""
    allowed_labels: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.GOTO


@dataclass
class ComputedGoto(ASTNode):
    labels: list = field(default_factory=list)
    expression: Any = None

    def __post_init__(self):
        self.node_type = NodeType.COMPUTED_GOTO


@dataclass
class ArithmeticIf(ASTNode):
    expression: Any = None
    neg_label: int = 0
    zero_label: int = 0
    pos_label: int = 0

    def __post_init__(self):
        self.node_type = NodeType.ARITHMETIC_IF


@dataclass
class Return(ASTNode):
    alternate_index: int = 0  # 0 = normal return, 1+ = alternate return
    alternate_var: str = ""   # variable name for runtime alternate return (e.g., 'return a')

    def __post_init__(self):
        self.node_type = NodeType.RETURN


@dataclass
class Stop(ASTNode):
    message: str = ""  # stop code or message

    def __post_init__(self):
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
    iostat_var: str = ""
    rec: Any = None
    pos: Any = None  # stream I/O position (POS=)
    file: str = ""
    status: str = ""
    access: str = ""
    form: str = ""
    recl: Any = None
    blank: str = ""
    position: str = ""
    action: str = ""
    delim: str = ""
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

    def __post_init__(self):
        self.node_type = NodeType.WRITE  # default, overridden by io_type


@dataclass
class Format(ASTNode):
    label: int = 0
    format_string: str = ""
    items: list = field(default_factory=list)
    # Fixed-format padding: list of STRING_LIT token values (before joining).
    # Used by code generator to insert column-72 spaces for gfortran builds.
    _string_lits: Optional[list[str]] = None

    def __post_init__(self):
        self.node_type = NodeType.FORMAT


@dataclass
class DataStmt(ASTNode):
    """DATA statement for static initialization."""
    targets: list = field(default_factory=list)  # variable/array names
    values: list = field(default_factory=list)    # initialization values
    implied_do: Any = None  # (var, start, end, step) or None
    groups: list = field(default_factory=list)  # (n_targets, n_values) per /.../ group
    target_groups: list = field(default_factory=list)  # targets per group (backward compat)
    value_groups: list = field(default_factory=list)   # values per group

    def __post_init__(self):
        self.node_type = NodeType.DATA


@dataclass
class SelectCase(ASTNode):
    expression: Any = None
    cases: list = field(default_factory=list)  # list of (case_expr, body)
    default_body: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.SELECT_CASE


@dataclass
class WhereConstruct(ASTNode):
    mask_expr: Any = None
    body: list = field(default_factory=list)
    elsewhere_body: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.WHERE


@dataclass
class ForallConstruct(ASTNode):
    indices: list = field(default_factory=list)  # list of (var, start, end, step)
    mask: Any = None
    body: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.FORALL


@dataclass
class Allocate(ASTNode):
    """ALLOCATE statement."""
    allocations: list = field(default_factory=list)  # list of {"name": var_name, "shape": [exprs]}
    stat_var: str = ""  # STAT= variable name

    def __post_init__(self):
        self.node_type = NodeType.ALLOCATE


@dataclass
class Deallocate(ASTNode):
    """DEALLOCATE statement."""
    allocations: list = field(default_factory=list)  # list of variable names
    stat_var: str = ""

    def __post_init__(self):
        self.node_type = NodeType.DEALLOCATE


@dataclass
class NullifyStmt(ASTNode):
    """NULLIFY statement (disassociate pointer)."""
    name: str = ""

    def __post_init__(self):
        self.node_type = NodeType.NULLIFY


@dataclass
class ArrayConstructor(ASTNode):
    """Array constructor: (/1, 2, 3, 4, 5/)."""
    values: list = field(default_factory=list)

    def __post_init__(self):
        self.node_type = NodeType.LITERAL  # treat as literal expression



@dataclass
class ImpliedDo(ASTNode):
    """Implied-DO: (expr, i=1,10) or (expr, i=1,10,2)."""
    body: Any = None         # expression to repeat
    var: str = ""            # loop variable
    start: Any = None        # start value
    end: Any = None          # end value
    step: Any = None         # step (default 1)

    def __post_init__(self):
        self.node_type = NodeType.ARRAY_REF  # reuse existing type


@dataclass
class UseStmt(ASTNode):
    """USE statement for module import, with optional ONLY: clause and rename pairs."""
    module_name: str = ""
    only_flag: bool = False      # True if ONLY: clause present
    rename_pairs: list = field(default_factory=list)  # [(local_name, original_name), ...]

    def __post_init__(self):
        self.node_type = NodeType.USE


# ── Expressions ────────────────────────────────────────────────────

@dataclass
class BinaryOp(ASTNode):
    op: str = ""    # + - * / ** .EQ. .NE. .LT. .LE. .GT. .GE. .AND. .OR. .EQV. .NEQV. //
    left: Any = None
    right: Any = None
    resolved_type: str = ""  # populated by semantic analysis

    def __post_init__(self):
        self.node_type = NodeType.BINARY_OP


@dataclass
class UnaryOp(ASTNode):
    op: str = ""    # - .NOT.
    operand: Any = None
    resolved_type: str = ""  # populated by semantic analysis

    def __post_init__(self):
        self.node_type = NodeType.UNARY_OP


@dataclass
class Literal(ASTNode):
    value: Any = None
    lit_type: str = ""  # INTEGER, REAL, DOUBLE, COMPLEX, LOGICAL, CHARACTER, HOLLERITH, HEX
    raw: str = ""       # Original source form (e.g., "0xFFFF" for BOZ hex literals)

    def __post_init__(self):
        self.node_type = NodeType.LITERAL


@dataclass
class Identifier(ASTNode):
    name: str = ""
    resolved_type: str = ""  # populated by semantic analysis

    def __post_init__(self):
        self.node_type = NodeType.IDENTIFIER


@dataclass
class ArrayRef(ASTNode):
    name: str = ""
    indices: list = field(default_factory=list)  # list of index expressions
    resolved_type: str = ""  # populated by semantic analysis

    def __post_init__(self):
        self.node_type = NodeType.ARRAY_REF


@dataclass
class SubstringRef(ASTNode):
    """Character substring: var(start:end) or arr(i)(start:end)."""
    target: Any = None  # Identifier or ArrayRef
    start: Any = None   # lower bound expression (1-based, inclusive)
    end: Any = None     # upper bound expression (1-based, inclusive)

    def __post_init__(self):
        self.node_type = NodeType.ARRAY_REF  # reuse existing type


@dataclass
class MemberAccess(ASTNode):
    """Fortran % member access: target%member"""
    target: Any = None
    member: str = ""

    def __post_init__(self):
        self.node_type = NodeType.MEMBER_ACCESS


@dataclass
class FunctionCall(ASTNode):
    name: str = ""
    args: list = field(default_factory=list)
    is_intrinsic: bool = False
    resolved_type: str = ""  # populated by semantic analysis

    def __post_init__(self):
        self.node_type = NodeType.FUNCTION_CALL


# ── Type mapping utilities ─────────────────────────────────────────
# All types use f2c_* typedef aliases so they can be reconfigured
# to match Fortran compiler flags (-fdefault-real-8, -i8, -r8, etc.)

FORTRAN_TO_C_TYPE = {
    "INTEGER":     "f2c_integer",
    "INTEGER*1":   "f2c_i1",
    "INTEGER*2":   "f2c_i2",
    "INTEGER*4":   "f2c_i4",
    "INTEGER*8":   "f2c_i8",
    "BYTE":        "f2c_i1",
    "REAL":        "f2c_real",
    "REAL*4":      "f2c_r4",
    "REAL*8":      "f2c_r8",
    "REAL*16":     "f2c_r16",
    "DOUBLE PRECISION": "f2c_double",
    "DOUBLEPRECISION":  "f2c_double",
    "COMPLEX":     "f2c_complex",
    "COMPLEX*8":   "f2c_complex",
    "COMPLEX*16":  "f2c_dcomplex",
    "COMPLEX*32":  "f2c_c32",
    "DOUBLE COMPLEX": "f2c_dcomplex",
    "LOGICAL":     "f2c_logical",
    "LOGICAL*1":   "f2c_l1",
    "LOGICAL*2":   "f2c_l2",
    "LOGICAL*4":   "f2c_logical",
    "CHARACTER":   "char",
}

FORTRAN_TO_C_SIZE = {
    "INTEGER":     4,
    "INTEGER*1":   1,
    "INTEGER*2":   2,
    "INTEGER*4":   4,
    "INTEGER*8":   8,
    "BYTE":        1,
    "REAL":        4,
    "REAL*4":      4,
    "REAL*8":      8,
    "REAL*16":     16,
    "DOUBLE PRECISION": 8,
    "COMPLEX":     8,
    "COMPLEX*8":   8,
    "COMPLEX*16":  16,
    "COMPLEX*32":  32,
    "LOGICAL":     4,
    "LOGICAL*1":   1,
    "LOGICAL*2":   2,
    "LOGICAL*4":   4,
}

FORTRAN_INTRINSIC_TO_C = {
    "ABS":    "f2c::abs",
    "IABS":   "f2c::abs",
    "DABS":   "std::fabs",
    "SQRT":   "std::sqrt",
    "DSQRT":  "std::sqrt",
    "CSQRT":  "f2c::f2c_csqrt",
    "CEXP":   "f2c::f2c_cexp",
    "CCOS":   "f2c::f2c_ccos",
    "CLOG":   "f2c::f2c_clog",
    "CSIN":   "f2c::f2c_csin",
    "CABS":   "f2c::abs",
    "CDABS":  "f2c::abs",
    "SIN":    "std::sin",
    "DSIN":   "std::sin",
    "COS":    "std::cos",
    "DCOS":   "std::cos",
    "TAN":    "std::tan",
    "DTAN":   "std::tan",
    "ACOS":   "std::acos",
    "ASIN":   "std::asin",
    "EXP":    "std::exp",
    "DEXP":   "std::exp",
    "LOG":    "std::log",
    "ALOG":   "std::log",
    "DLOG":   "std::log",
    "LOG10":  "std::log10",
    "ALOG10": "std::log10",
    "DLOG10": "std::log10",
    "SIGN":   "f2c::sign_real",
    "DSIGN":  "f2c::sign_double",
    "ISIGN":  "f2c::sign_int",
    "DIM":    "f2c::dim_real",
    "IDIM":   "f2c::dim_int",
    "DDIM":   "f2c::dim_double",
    "MAX":    "f2c::max_double",
    "MAX0":   "f2c::max0",
    "MAX1":   "f2c::max1",
    "AMAX0":  "f2c::amax0",
    "AMAX1":  "f2c::amax1",
    "DMAX1":  "f2c::dmax1",
    "MIN":    "f2c::min_double",
    "MIN0":   "f2c::min0",
    "MIN1":   "f2c::min1",
    "AMIN0":  "f2c::amin0",
    "AMIN1":  "f2c::amin1",
    "DMIN1":  "f2c::dmin1",
    "MOD":    "f2c::mod_int",
    "AMOD":   "std::fmod",
    "DMOD":   "std::fmod",
    "INT":    "static_cast<f2c_integer>",
    "IFIX":   "static_cast<f2c_integer>",
    "IDINT":  "static_cast<f2c_integer>",
    "REAL":   "f2c::real",
    "FLOAT":  "static_cast<f2c_real>",
    "DBLE":   "f2c::dble",
    "DREAL":  "f2c::dreal",
    "DFLOAT": "static_cast<double>",
    "CMPLX":  "f2c::cmplx_float",
    "DCMPLX": "f2c::cmplx_double",
    "CONJG":  "f2c::conjg",
    "DCONJG": "f2c::dconjg",
    "AIMAG":  "f2c::aimag",
    "IMAG":   "f2c::aimag",
    "DIMAG":  "f2c::dimag",
    "AINT":   "std::trunc",
    "DINT":   "std::trunc",
    "ANINT":  "f2c::anint",
    "DNINT":  "f2c::anint",
    "NINT":   "f2c::nint",
    "IDNINT": "f2c::nint",
    "LEN":    "strlen",
    "INDEX":  "f2c::index",
    "ICHAR":  "f2c::ichar",
    "CHAR":   "static_cast<char>",
    "LNBLNK": "f2c::lnblnk",
    "DACOS":  "std::acos",
    "DASIN":  "std::asin",
    "DATAN":  "std::atan",
    "DATAN2": "std::atan2",
    "CEILING": "f2c::ceiling",
    "FLOOR":   "f2c::floor",
    "AND":         "f2c::bit_and",
    "OR":          "f2c::bit_or",
    "XOR":         "f2c::bit_xor",
    "NOT":         "f2c::bit_not",
    "IAND":        "f2c::bit_iand",
    "IOR":         "f2c::bit_ior",
    "IEOR":        "f2c::bit_ieor",
    "TRANSFER":    "f2c::transfer",
    "BTEST":       "f2c::btest",
    "IBCLR":       "f2c::ibclr",
    "IBSET":       "f2c::ibset",
    "ISHFT":       "f2c::ishft",
    "SUM":         "f2c::sum",
    "PRODUCT":     "f2c::product",
    "MAXVAL":      "f2c::maxval",
    "MINVAL":      "f2c::minval",
    "MAXLOC":      "f2c::maxloc",
    "MINLOC":      "f2c::minloc",
    "EXIT":        "std::exit",
    "SIZE":        "f2c::size",
    "DOT_PRODUCT": "f2c::dot_product",
    "MATMUL":      "f2c::matmul",
    "TRANSPOSE":   "f2c::transpose",
    "ANY":         "f2c::any",
    "ALL":         "f2c::all",
    "COUNT":       "f2c::count",
    "CSHIFT":      "f2c::cshift",
    "EOSHIFT":     "f2c::eoshift",
    "PACK":        "f2c::pack",
    "UNPACK":      "f2c::unpack",
    "RESHAPE":     "f2c::reshape",
    "ADJUSTL":     "f2c::adjustl",
    "ADJUSTR":     "f2c::adjstr",
    "ATAN":        "std::atan",
    "ATAN2":       "std::atan2",
    "ATAND":       "f2c::atand",
    "COSD":        "f2c::cosd",
    "SIND":        "f2c::sind",
    "TAND":        "f2c::tand",
    "ASSOCIATED":  "f2c::associated",
    "LOC":         "f2c::loc",
    "MALLOC":      "f2c::fortran_malloc",
    "FREE":        "f2c::fortran_free",
    "TANH":        "f2c::tanh",
    "DTANH":       "f2c::tanh",
    "SINH":        "f2c::sinh",
    "COSH":        "f2c::cosh",
    "ERF":         "std::erf",
    "ERFC":        "std::erfc",
    "GAMMA":       "std::tgamma",
    "LGAMMA":      "std::lgamma",
    "LGE":    "f2c::lge",
    "LGT":    "f2c::lgt",
    "LLE":    "f2c::lle",
    "LLT":    "f2c::llt",
    "SNGL":   "f2c::sngl",
    "SIZEOF": "sizeof",
    "HUGE":   "f2c::huge",
    "PRESENT": "present_",
    "SYSTEM":  "f2c::fortran_system",
    "IARGC":   "f2c::iargc",
    "RAND":    "f2c::rand",
    "RAN":     "f2c::rand",
    "KIND":    "f2c::kind",
    "SELECTED_INT_KIND": "f2c::selected_int_kind",
}

# ── Complete set of Fortran intrinsic names handled by deepf2c ────
# This is the union of:
#   - FORTRAN_INTRINSIC_TO_C keys (mapped to runtime C++ functions)
#   - Character intrinsics handled inline by the codegen expression layer
#   - Runtime-handled subroutines (IDATE, ITIME)
# All names in UPPER CASE.
INTRINSIC_NAMES: frozenset = frozenset().union(
    FORTRAN_INTRINSIC_TO_C.keys(),
    {"TRIM", "LEN_TRIM", "SCAN", "VERIFY", "REPEAT", "IDATE", "ITIME", "ETIME",
     "DATE", "TIME", "CPU_TIME", "GETENV", "KIND", "SELECTED_INT_KIND",
     "RANDOM_NUMBER", "DATE_AND_TIME"},
)

# ── Symbol Table ───────────────────────────────────────────────────

@dataclass
class SymbolInfo:
    """Information about a symbol (variable, function, subroutine)."""
    name: str = ""
    sym_type: str = ""        # VARIABLE, SUBROUTINE, FUNCTION, COMMON, PARAMETER
    data_type: str = ""       # INTEGER, REAL, etc.
    kind: int = 0
    length: int = 0           # for CHARACTER
    dimension: list = field(default_factory=list)
    is_array: bool = False
    is_external: bool = False
    is_intrinsic: bool = False
    is_parameter: bool = False
    is_elemental: bool = False
    param_value: Any = None
    common_name: str = ""
    file_id: str = ""
    line: int = 0


@dataclass
class CommonBlockInfo:
    """Information about a COMMON block across all files."""
    name: str = ""             # COMMON block name ("" for blank)
    symbol_name: str = ""      # Linker symbol name
    members: list = field(default_factory=list)  # list of SymbolInfo
    max_size: int = 0
    block_data_init: dict = field(default_factory=dict)
    referenced_files: list = field(default_factory=list)


# ── Derived Type Support ──────────────────────────────────────────

@dataclass
class TypeMember:
    """Information about a member of a derived type (TYPE block)."""
    name: str = ""
    var_type: str = ""       # INTEGER, REAL, etc.
    kind: int = 0
    char_len: int = 0
    dimension: list = field(default_factory=list)
    initial_value: Any = None
    is_pointer: bool = False


@dataclass
class TypeDeclaration(ASTNode):
    """Fortran derived type definition: TYPE :: name ... END TYPE"""
    name: str = ""
    members: list = field(default_factory=list)  # list of TypeMember
    is_sequence: bool = False

    def __post_init__(self):
        self.node_type = NodeType.TYPE_DECLARATION


@dataclass
class StructureDeclaration(ASTNode):
    """DEC STRUCTURE definition: STRUCTURE /name/ ... END STRUCTURE"""
    name: str = ""
    members: list = field(default_factory=list)  # list of TypeMember

    def __post_init__(self):
        self.node_type = NodeType.STRUCTURE_DECLARATION


@dataclass
class InterfaceBlock(ASTNode):
    """Fortran INTERFACE block: INTERFACE [name] ... END INTERFACE"""
    name: str = ""
    procedures: list = field(default_factory=list)  # list of specific procedure names

    def __post_init__(self):
        self.node_type = NodeType.INTERFACE
