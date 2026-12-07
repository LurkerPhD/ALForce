"""Parser/typer facts a derived type's NAME and its EXTENDS clause state.

Both are source-syntax facts the parser owns, and both reached the member
lookup as "this object has no such component" when they were dropped:

* Fortran has no reserved words, so a derived type may be named after a
  keyword (``type(data)``).  Reading only IDENTIFIER tokens for the type's
  name left the declaration's derived type unnamed and every ``y%c`` untyped.
* ``EXTENDS(parent)`` (F2018 7.5.1) makes every component of the parent a
  component of the child, reached through the parent component the emitter
  declares.  Dropping the clause hid those components.
"""

from alforce.lexer.lexer import tokenize
from alforce.parser.parser import FortranParser


def _parse(src: str):
    p = FortranParser(tokenize(src, source_file="t.f90", free_format=True))
    units = p.parse()
    assert not p.errors, p.errors
    return units


def _type_decls(node):
    """Every TypeDeclaration reachable from *node* (a unit or a statement)."""
    from alforce.ast_nodes import TypeDeclaration
    found = []
    if isinstance(node, TypeDeclaration):
        found.append(node)
    body = getattr(node, "body", None)
    for item in (body or []):
        found.extend(_type_decls(item))
    return found


def test_keyword_named_derived_type_keeps_its_name():
    units = _parse("""
type data
   character(len=5) :: c
end type data
type(data) :: y
y%c = 'abc'
end
""")
    decls = _type_decls(units[0])
    assert [d.name.lower() for d in decls] == ["data"]
    body = units[0].body
    decl = [b for b in body if getattr(b, "var_type", "")][0]
    assert decl.var_type.upper() == "TYPE(DATA)"


def test_extends_records_the_parent_and_keeps_members():
    units = _parse("""
type parent
   integer :: a
end type
type, extends(parent) :: child
   integer :: b
end type
""")
    child = _type_decls(units[0])[1]
    assert child.name.lower() == "child"
    assert child.extends == "parent"
    assert [m.name for m in child.members] == ["b"]


def test_extends_after_an_attribute_in_the_same_list():
    units = _parse("""
type, public, extends(base) :: derived
   integer :: n
end type
""")
    derived = _type_decls(units[0])[0]
    assert derived.extends == "base"
    assert derived.name.lower() == "derived"
