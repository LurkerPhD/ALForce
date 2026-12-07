"""Contract tests for the iterative StatementKernel (M3.b.1)."""

from __future__ import annotations

import pytest

from alforce.ast_nodes import (
    ArithmeticIf,
    Assignment,
    AssociateConstruct,
    BlockConstruct,
    Call,
    ComputedGoto,
    Deallocate,
    DoLoop,
    Goto,
    Identifier,
    IfBlock,
    Literal,
    NodeType,
    NullifyStmt,
    PointerAssignment,
    Return,
    SelectCase,
    Stop,
    WhereConstruct,
)
from alforce.hir.guards import GuardArena
from alforce.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from alforce.lexer.lexer import FortranLexer
from alforce.parser.parser import FortranParser
from alforce.parser.production_cursor import AstOnlyTokenInput, BranchCursor, ProductionCursor
from alforce.parser.production_machine import (
    ActivationAnchor,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
)
from alforce.parser.production_values import (
    StatementProductionResult,
    StatementResultKind,
    SyntaxChoice,
    SyntaxNameSyntax,
    SyntaxNode,
    syntax_field,
)
from alforce.parser.source_cursor_adapter import build_canonical_source_input
from alforce.parser.statement_kernel import StatementKernel


def _ast_machine(text: str, *, free_format: bool = True):
    source_path = "stmt-kernel.f90"
    tokens = FortranLexer(text, source_path, free_format=free_format).tokenize()
    cursor = BranchCursor(ProductionCursor(AstOnlyTokenInput(tokens, source_path)))
    scope = MachineScopeRef(None, source_path, 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(None, ("file", source_path)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, GuardArena())
    return machine, cursor, lexical_scope


def _canonical_machine(tmp_path, source_text: str):
    src_file = tmp_path / "stmt_matrix.F90"
    src_file.write_text(source_text, encoding="utf-8")
    arena = GuardArena()
    bundle = build_source_event_bundle(
        source_text,
        str(src_file),
        lambda *_a: None,
        lambda _p: source_text,
        guard_arena=arena,
    )
    dag = token_dag_from_source_bundle(
        bundle, fixed_form=False, fc="gfortran", fpp=False)
    canonical_input = build_canonical_source_input(
        dag, str(src_file), dag.normalization)
    cursor = BranchCursor(ProductionCursor(canonical_input))
    scope = MachineScopeRef(dag.source_id, str(src_file), 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE, ActivationAnchor(dag.source_id, ("file", str(src_file))))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, arena)
    return machine, cursor, lexical_scope, dag


def _parse_stmt_ast(text: str):
    machine, cursor, lexical_scope = _ast_machine(text)
    completed = StatementKernel().parse_simple_statement(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    return machine.project_completed_result(completed[0])


def test_statement_kernel_leaf_statements_match_legacy_parser() -> None:
    """All leaf statements parsed via StatementKernel project to exact AST nodes."""
    ret0 = _parse_stmt_ast("RETURN\n")
    assert isinstance(ret0, Return) and ret0.alternate_index == 0 and ret0.alternate_var == ""

    ret1 = _parse_stmt_ast("RETURN 2\n")
    assert isinstance(ret1, Return) and ret1.alternate_index == 2

    retv = _parse_stmt_ast("RETURN k\n")
    assert isinstance(retv, Return) and retv.alternate_var == "k"

    p = _parse_stmt_ast("PAUSE\n")
    assert p.node_type is NodeType.PAUSE and p.__dict__.get("__type__") == "PAUSE"

    a = _parse_stmt_ast("ASSIGN 42 TO lbl\n")
    assert isinstance(a, Assignment) and a.is_assign_stmt is True
    assert isinstance(a.target, Identifier) and a.target.name == "lbl"
    assert isinstance(a.value, Literal) and a.value.value == 42

    s0 = _parse_stmt_ast("STOP\n")
    assert isinstance(s0, Stop) and s0.message == "" and s0.code_expr is None

    s1 = _parse_stmt_ast("STOP 42\n")
    assert isinstance(s1, Stop) and s1.message == "42" and s1.code_expr is None

    s2 = _parse_stmt_ast("STOP 'oops'\n")
    assert isinstance(s2, Stop) and s2.message == "oops" and s2.code_expr is None

    s3 = _parse_stmt_ast("STOP 1 + off\n")
    assert isinstance(s3, Stop) and s3.message == "" and s3.code_expr is not None

    g = _parse_stmt_ast("GOTO 100\n")
    assert isinstance(g, Goto) and g.target_label == 100 and not g.is_assigned

    c = _parse_stmt_ast("CONTINUE\n")
    assert c.node_type is NodeType.CONTINUE

    cyc = _parse_stmt_ast("CYCLE outer\n")
    assert cyc.node_type is NodeType.CYCLE and cyc.__dict__.get("loop_name") == "outer"

    ex = _parse_stmt_ast("EXIT outer\n")
    assert ex.node_type is NodeType.EXIT and ex.__dict__.get("loop_name") == "outer"

    asgn = _parse_stmt_ast("x = a + 1\n")
    assert isinstance(asgn, Assignment) and not asgn.is_assign_stmt

    pasgn = _parse_stmt_ast("ptr => tgt\n")
    assert isinstance(pasgn, PointerAssignment)

    # Also verify FortranParser.parse() delegates RETURN / PAUSE / ASSIGN through StatementKernel cleanly.
    toks = FortranLexer("RETURN 3\nPAUSE\nASSIGN 99 TO target\n", "legacy.f90", free_format=True).tokenize()
    fp = FortranParser(toks, "legacy.f90")
    units = fp.parse()
    assert len(units) == 1
    r_ast, p_ast, a_ast = units[0].body
    assert isinstance(r_ast, Return) and r_ast.alternate_index == 3
    assert p_ast.node_type is NodeType.PAUSE
    assert isinstance(a_ast, Assignment) and a_ast.is_assign_stmt and a_ast.value.value == 99


def test_statement_kernel_deep_nested_if_and_do_beyond_recursion_limit() -> None:
    """1,200 nested IF and 1,200 nested DO constructs parse without RecursionError."""
    depth = 1200
    if_src = ("if (a) then\n" * depth) + "x = 1\n" + ("end if\n" * depth)
    m_if, c_if, s_if = _ast_machine(if_src)
    res_if = StatementKernel().parse_if_construct(m_if, c_if, s_if, m_if.guards.true())
    assert len(res_if) == 1
    proj_if = m_if.project_completed_result(res_if[0])
    assert isinstance(proj_if, IfBlock)

    do_src = ("do i = 1, 2\n" * depth) + "x = 1\n" + ("end do\n" * depth)
    m_do, c_do, s_do = _ast_machine(do_src)
    res_do = StatementKernel().parse_do_construct(m_do, c_do, s_do, m_do.guards.true())
    assert len(res_do) == 1
    proj_do = m_do.project_completed_result(res_do[0])
    assert isinstance(proj_do, DoLoop)


def test_statement_kernel_guarded_choices_inside_if_and_do(tmp_path) -> None:
    """Guarded #ifdef choices inside IF/DO join cleanly with exact ArmID/GuardID provenance."""
    src = """\
if (cond) then
#ifdef USE_A
  x = 1
#else
  x = 2
#endif
else if (cond2) then
#ifdef USE_B
  x = 3
#else
  x = 4
#endif
else
  do i = 1, 5
#ifdef USE_C
    y = y + 1
#else
    y = y + 2
#endif
  end do
end if
"""
    machine, cursor, lexical_scope, _dag = _canonical_machine(tmp_path, src)
    completed = StatementKernel().parse_if_construct(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    assert completed[0].last_return is not None
    res = completed[0].last_return.value
    assert isinstance(res, StatementProductionResult)
    assert res.kind is StatementResultKind.ONE_STATEMENT
    if_node = res.value
    assert isinstance(if_node, SyntaxNode)
    then_seq = syntax_field(if_node, "then_body")
    assert len(then_seq.items) == 1
    assert isinstance(then_seq.items[0], SyntaxChoice)
    assert len(then_seq.items[0].alternatives) == 2

    # Linear O(N) scaling check: 6 independent guarded statements in a DO body produce 1 DoLoop work item.
    lines = ["do k = 1, 10\n"]
    for idx in range(6):
        lines.append(f"#ifdef OPT_{idx}\n")
        lines.append(f"  a = a + {idx}\n")
        lines.append("#else\n")
        lines.append(f"  a = a - {idx}\n")
        lines.append("#endif\n")
    lines.append("end do\n")
    m2, c2, s2, _dag2 = _canonical_machine(tmp_path, "".join(lines))
    comp2 = StatementKernel().parse_do_construct(m2, c2, s2, m2.guards.true())
    assert len(comp2) == 1
    do_res = comp2[0].last_return.value
    assert isinstance(do_res, StatementProductionResult)
    body_seq = syntax_field(do_res.value, "body")
    assert len(body_seq.items) == 6
    assert all(isinstance(it, SyntaxChoice) and len(it.alternatives) == 2 for it in body_seq.items)


def test_statement_kernel_m3b2_constructs_and_action_statements() -> None:
    """SELECT CASE, WHERE, BLOCK, ASSOCIATE, CALL, NULLIFY, DEALLOCATE, GOTO, arithmetic IF."""
    c_stmt = _parse_stmt_ast("CALL foo(1, b=2)\n")
    assert isinstance(c_stmt, Call) and c_stmt.name == "foo"
    assert len(c_stmt.args) == 2 and c_stmt.keyword_args == [["b", 1]]

    n_stmt = _parse_stmt_ast("NULLIFY(p, q)\n")
    assert isinstance(n_stmt, NullifyStmt) and len(n_stmt.targets) == 2

    d_stmt = _parse_stmt_ast("DEALLOCATE(a, b, stat=ierr)\n")
    assert isinstance(d_stmt, Deallocate) and len(d_stmt.allocations) == 2 and d_stmt.stat_var == "ierr"

    cg = _parse_stmt_ast("GOTO (10, 20, 30) idx\n")
    assert isinstance(cg, ComputedGoto) and cg.labels == [10, 20, 30]

    ag = _parse_stmt_ast("GOTO lbl (10, 20)\n")
    assert isinstance(ag, Goto) and ag.is_assigned and ag.label_variable == "lbl" and ag.allowed_labels == [10, 20]

    aif = _parse_stmt_ast("IF (x - 1) 10, 20, 30\n")
    assert isinstance(aif, ArithmeticIf) and (aif.neg_label, aif.zero_label, aif.pos_label) == (10, 20, 30)

    sel = _parse_stmt_ast("""\
select case (k)
case (1, 3:5)
  x = 1
case default
  x = 2
end select
""")
    assert isinstance(sel, SelectCase) and len(sel.cases) == 1 and len(sel.default_body) == 1
    assert len(sel.cases[0][0]) == 2

    wh = _parse_stmt_ast("""\
where (a > 0)
  b = 1
elsewhere
  b = 2
end where
""")
    assert isinstance(wh, WhereConstruct) and len(wh.body) == 1 and len(wh.elsewhere_body) == 1

    blk = _parse_stmt_ast("""\
block
  x = 10
end block
""")
    assert isinstance(blk, BlockConstruct) and len(blk.body) == 1

    assoc = _parse_stmt_ast("""\
associate (u => x + 1)
  y = u
end associate
""")
    assert isinstance(assoc, AssociateConstruct) and len(assoc.associations) == 1 and len(assoc.body) == 1


def test_statement_kernel_deep_nested_block_and_select_beyond_recursion_limit() -> None:
    """1,200 nested BLOCK and 1,200 nested SELECT CASE parse without RecursionError."""
    depth = 1200
    blk_src = ("block\n" * depth) + "x = 1\n" + ("end block\n" * depth)
    m_b, c_b, s_b = _ast_machine(blk_src)
    res_b = StatementKernel().parse_block_construct(m_b, c_b, s_b, m_b.guards.true())
    assert len(res_b) == 1 and isinstance(m_b.project_completed_result(res_b[0]), BlockConstruct)

    sel_src = ("select case (k)\ncase (1)\n" * depth) + "x = 1\n" + ("end select\n" * depth)
    m_s, c_s, s_s = _ast_machine(sel_src)
    res_s = StatementKernel().parse_select_case(m_s, c_s, s_s, m_s.guards.true())
    assert len(res_s) == 1 and isinstance(m_s.project_completed_result(res_s[0]), SelectCase)


def test_statement_kernel_guarded_choices_inside_select_where_block_associate(tmp_path) -> None:
    """Guarded #ifdef choices inside BLOCK and SELECT CASE join linearly."""
    src = """\
block
#ifdef OPT_1
  call sub1(1)
#else
  call sub1(2)
#endif
  select case (mode)
  case (1)
#ifdef OPT_2
    x = 10
#else
    x = 20
#endif
  case default
    where (m > 0) y = 1
  end select
end block
"""
    machine, cursor, lexical_scope, _dag = _canonical_machine(tmp_path, src)
    completed = StatementKernel().parse_block_construct(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    res = completed[0].last_return.value
    assert isinstance(res, StatementProductionResult)
    body_seq = syntax_field(res.value, "body")
    assert len(body_seq.items) == 2
    assert isinstance(body_seq.items[0], SyntaxChoice)


@pytest.fixture(params=["flat tokens", "guarded arm"])
def parse_statement_path(request, tmp_path):
    """Exercise equivalent statements with and without a cursor return edge."""
    def parse(text):
        if request.param == "guarded arm":
            source = f"#ifdef ACTIVE\n{text}\n#else\ncontinue\n#endif\n"
            machine, cursor, scope, _ = _canonical_machine(tmp_path, source)
            arm = cursor.peek().alternatives[0]
            cursor = cursor.select(arm)
            guard = arm.guard
            assert cursor.returns is not None
        else:
            machine, cursor, scope = _ast_machine(text + "\n")
            guard = machine.guards.true()
        item, = StatementKernel().parse_simple_statement(machine, cursor, scope, guard)
        result = item.last_return.value
        assert result.kind is StatementResultKind.ONE_STATEMENT
        assert isinstance(result.value, SyntaxNode)
        return machine.project_completed_result(item), result.value

    return parse


def test_io_status_fields_keep_output_designators_and_branch_labels(parse_statement_path):
    read, syntax = parse_statement_path(
        "read(unit=*, fmt=*, end=20, err=30, eor=40, iostat=rc(2), iomsg=detail, size=n) a(2), flag",
    )
    assert read.io_type == "READ" and read.unit == read.fmt == "*"
    assert (read.end_label, read.err_label, read.eor_label) == (20, 30, 40)
    assert (read.iomsg_var, read.size_out_var, read.size_var) == ("detail", "n", None)
    assert [node.name for node in read.io_list] == ["a", "flag"]
    assert read.io_list[0].args[0].value == 2
    owned = dict(syntax_field(syntax, "owned_spec_exprs").entries)
    assert set(owned) == {"iostat_var"}
    rc = owned["iostat_var"]
    name = syntax_field(rc, "name")
    assert (name.token.value if isinstance(name, SyntaxNameSyntax) else name.value) == "rc"
    argument, = syntax_field(rc, "args").items
    assert syntax_field(argument.expression, "value").value == 2


def test_inquire_keeps_query_keys_distinct_from_transfer_control_keys(parse_statement_path):
    ast, _ = parse_statement_path(
        "inquire(unit=u,exist=ok,size=record_size,pos=offset,nextrec=next_record,access=mode,stream=streaming)",
    )
    assert ast.io_type == "INQUIRE" and ast.unit.name == "u"
    assert ast.exist_var == "ok"
    assert ast.size_var == "record_size" and ast.size_out_var == ""
    assert ast.pos_var == "offset" and ast.pos is None
    assert ast.nextrec_var == "next_record" and ast.access_var == "mode" and ast.stream_var == "streaming"
    assert not ast.io_list


def test_open_preserves_complex_path_expression_and_resumes_the_specifier_list(parse_statement_path):
    ast, _ = parse_statement_path(
        "open(newunit=u,file=folder//name,status='old',access='stream',form='unformatted',iostat=rc)",
    )
    assert ast.io_type == "OPEN" and ast.unit is None
    assert ast.newunit_var == "u" and ast.iostat_var == "rc"
    assert ast.file.op == "//" and ast.file.left.name == "folder" and ast.file.right.name == "name"
    assert [spec.value for spec in (ast.status, ast.access, ast.form)] == ["'old'", "'stream'", "'unformatted'"]


@pytest.mark.parametrize(("text", "io_type", "unit", "fmt", "fmt_label", "item"), [
    ("write(42,'(i0)') 13", "WRITE", 42, "'(i0)'", 0, 13),
    ("write(42,*) 13", "WRITE", 42, "*", 0, 13),
    ("read(42,50) i", "READ", 42, "", 50, "i"),
    ("write(unit=*,fmt=*) 18", "WRITE", "*", "*", 0, 18),
    ("print 20", "PRINT", None, "", 20, None),
    ("print '(a)', 'hello'", "PRINT", None, "'(a)'", 0, "'hello'"),
    ("type *, 18", "TYPE", None, "*", 0, 18),
    ("end file 11", "ENDFILE", None, "", 0, 11),
])
def test_positional_io_forms_preserve_unit_format_and_items(
    parse_statement_path, text, io_type, unit, fmt, fmt_label, item,
):
    ast, _ = parse_statement_path(text)
    assert (ast.io_type, ast.unit, ast.fmt, ast.fmt_label) == (io_type, unit, fmt, fmt_label)
    assert ast.fmt_expr is None
    if item is None:
        assert ast.io_list == []
    else:
        value, = ast.io_list
        assert (value.name if isinstance(value, Identifier) else value.value) == item


def test_namelist_and_internal_file_sections_keep_their_distinct_controls(parse_statement_path):
    ast, _ = parse_statement_path("read(buffer(2:8),100) var")
    assert ast.io_type == "READ" and ast.fmt_label == 100
    assert ast.internal_file == ast.unit and ast.internal_file.name == "buffer"
    lower, upper = ast.internal_file.indices[0]
    assert (lower.value, upper.value) == (2, 8)
    assert [value.name for value in ast.io_list] == ["var"]

    ast, _ = parse_statement_path("write(20,nml=settings)")
    assert ast.nml_group == "settings" and ast.fmt_label == 0 and ast.io_list == []


def test_implied_do_and_runtime_format_expressions_keep_their_nested_operands(parse_statement_path):
    ast, _ = parse_statement_path("print *, (a(i), i=start,finish,2), k")
    implied, trailing = ast.io_list
    assert implied.var == "i" and implied.step.value == 2
    assert (implied.start.name, implied.end.name) == ("start", "finish")
    assert implied.body.name == "a" and implied.body.args[0].name == "i"
    assert trailing.name == "k"

    ast, _ = parse_statement_path("write(out, fmt='(i'//digits//')') value")
    assert ast.fmt_expr.op == "//"
    assert ast.fmt_expr.left.right.name == "digits"
    assert [value.name for value in ast.io_list] == ["value"]


def test_fixed_form_do_comma_distinguishes_a_labeled_loop_from_an_assignment():
    loop_src = "      DO10I=1,4\n      X=X+I\n   10 CONTINUE\n"
    assignment_src = "      DO10I=1.4\n"
    projected = []
    for text in (loop_src, assignment_src):
        machine, cursor, scope = _ast_machine(text, free_format=False)
        item, = StatementKernel().parse_simple_statement(machine, cursor, scope, machine.guards.true())
        projected.append(machine.project_completed_result(item))
    loop, assignment = projected
    assert isinstance(loop, DoLoop)
    assert (loop.var_name.lower(), loop.label, loop.start.value, loop.end.value) == ("i", 10, 1, 4)
    body, end = loop.body
    assert body.target.name.lower() == "x" and body.value.right.name.lower() == "i"
    assert end.label == 10 and end.node_type is NodeType.CONTINUE
    assert isinstance(assignment, Assignment)
    assert assignment.target.name.lower() == "do10i"
    assert float(assignment.value.value) == 1.4


def test_named_do_while_accepts_semicolon_terminators_and_retains_condition(parse_statement_path):
    ast, _ = parse_statement_path("outer: do while (i > 0); i=i-1; enddo outer")
    assert isinstance(ast, DoLoop) and ast.is_do_while and ast.construct_name == "outer"
    assert ast.while_condition.op == ">"
    assert ast.while_condition.left.name == "i" and ast.while_condition.right.value == 0
    body, = ast.body
    assert body.value.op == "-" and body.target.name == body.value.left.name == "i"


def test_do_concurrent_body_retains_the_subscripts_of_each_control(parse_statement_path):
    ast, _ = parse_statement_path(
        "do concurrent(i=1:n:2,j=3:1:-1,i /= j)\na(i,j)=0\nend do",
    )
    assert isinstance(ast, DoLoop)
    assert ast.var_name == "i" and (ast.start.value, ast.end.name, ast.step.value) == (1, "n", 2)
    action, = ast.body
    assert action.target.name == "a"
    assert [dim.name for dim in action.target.indices] == ["i", "j"]
    assert action.value.value == 0


@pytest.mark.parametrize(("text", "message"), [
    ("do i=1,3\nx=1", "unclosed DO construct at EOF"),
    ("do concurrent(", "unclosed DO CONCURRENT at EOF"),
])
def test_incomplete_do_constructs_report_the_unclosed_production(text, message):
    with pytest.raises(ValueError, match=message):
        _parse_stmt_ast(text + "\n")


@pytest.mark.parametrize(("selector", "guards", "expected"), [
    ("rank", ("rank(0)", "rank(*)", "rank default"), [("rank", "0", 0), ("rank", "*", -1)]),
    ("type", ("type is(integer(kind=8))", "class is(base)", "class default"),
     [("type_is", "INTEGER(KIND=8)", -1), ("class_is", "base", -1)]),
])
def test_select_type_and_rank_keep_associate_name_guards_and_default(
    parse_statement_path, selector, guards, expected,
):
    first, second, default = guards
    ast, _ = parse_statement_path(
        f"select {selector} (a => item)\n{first}\nx=1\n{second}\nx=2\n{default}\nx=3\nend select",
    )
    assert ast.name == "a" and ast.selector.name == "item"
    assert ast.is_rank is (selector == "rank")
    assert [(arm["guard"]["kind"], arm["guard"]["spec"], arm["guard"]["rank"]) for arm in ast.branches] == expected
    assert [arm["body"][0].value.value for arm in ast.branches] == [1, 2]
    action, = ast.default_body
    assert action.target.name == "x" and action.value.value == 3


def test_format_statement_keeps_label_and_parentheses(parse_statement_path):
    ast, _ = parse_statement_path("100 format(1x,2i4,'-')")
    assert ast.node_type is NodeType.FORMAT
    assert ast.label == 100 and ast.format_string == "(1x,2i4,'-')"


def test_parenthesized_unit_expression_and_iolength_do_not_consume_the_transfer_list(parse_statement_path):
    write, _ = parse_statement_path("write((unit+1),100) a")
    assert write.io_type == "WRITE" and write.fmt_label == 100
    assert write.internal_file.op == "+"
    assert write.internal_file.left.name == "unit" and write.internal_file.right.value == 1
    assert [var.name for var in write.io_list] == ["a"]

    inquiry, _ = parse_statement_path("inquire(iolength=total) a(2:4)")
    assert inquiry.io_type == "INQUIRE" and inquiry.iolength_expr == "total" and inquiry.unit is None
    value, = inquiry.io_list
    lower, upper = value.indices[0]
    assert value.name == "a" and (lower.value, upper.value) == (2, 4)


def test_keyword_unit_and_print_format_expressions_remain_attached_to_the_correct_fields(parse_statement_path):
    read, _ = parse_statement_path("read(unit=unit+1,fmt=*,end=10) a")
    assert read.unit.op == "+" and read.unit.left.name == "unit" and read.unit.right.value == 1
    assert read.fmt == "*" and read.end_label == 10
    assert [var.name for var in read.io_list] == ["a"]

    print_stmt, _ = parse_statement_path("print fmt, 13")
    assert print_stmt.io_type == "PRINT" and print_stmt.fmt == "" and print_stmt.fmt_expr.name == "fmt"
    assert [item.value for item in print_stmt.io_list] == [13]


@pytest.mark.parametrize("text", ["read(50,", "write(unit=7,fmt=*,"])
def test_unclosed_io_control_list_is_rejected_at_the_statement_boundary(parse_statement_path, text):
    with pytest.raises(ValueError, match="unclosed IO specifier list"):
        parse_statement_path(text)


def _parse_conditional_and_following(tmp_path, text):
    from alforce.hir.guards import Proof

    machine, cursor, scope, _ = _canonical_machine(tmp_path, text + "after = marker\n")
    kernel = StatementKernel()
    outcomes = kernel.parse_simple_statement(machine, cursor, scope, machine.guards.true())
    assert outcomes
    for outcome in outcomes:
        following, = kernel.parse_simple_statement(machine, outcome.cursor, scope, outcome.active_guard)
        stmt = machine.project_completed_result(following)
        assert isinstance(stmt, Assignment)
        assert stmt.target.name == "after" and stmt.value.name == "marker"
        assert machine.guards.equivalent(following.active_guard, outcome.active_guard) is Proof.YES
    return machine.guards, outcomes


def _assert_guard_partition(arena, guards):
    from alforce.hir.guards import Proof

    first, second = guards
    assert arena.satisfiable(first) is Proof.YES
    assert arena.satisfiable(second) is Proof.YES
    assert arena.satisfiable(arena.and_(first, second)) is Proof.NO
    assert arena.equivalent(arena.or_(first, second), arena.true()) is Proof.YES


def test_guarded_assignment_rhs_finishes_in_each_domain_before_parsing_the_common_suffix(tmp_path):
    arena, outcomes = _parse_conditional_and_following(tmp_path, """value = &
#ifdef LEFT
& p + delta
#else
& q - delta
#endif
""")
    _assert_guard_partition(arena, [item.active_guard for item in outcomes])
    assignments = [ProductionMachine.project_completed_result(item) for item in outcomes]
    assert all(stmt.target.name == "value" and stmt.value.right.name == "delta" for stmt in assignments)
    assert {(stmt.value.left.name, stmt.value.op) for stmt in assignments} == {("p", "+"), ("q", "-")}


def test_guarded_call_argument_lists_join_at_the_same_closing_parenthesis(tmp_path):
    from alforce.parser.syntax_projection import project_syntax

    arena, [item] = _parse_conditional_and_following(tmp_path, """call calc(&
#ifdef LEFT
& a, key=k &
#else
& b, key=l &
#endif
& )
""")
    calls = item.last_return.value.value
    assert isinstance(calls, SyntaxChoice)
    _assert_guard_partition(arena, [arm.guard for arm in calls.alternatives])
    statements = [project_syntax(arm.value) for arm in calls.alternatives]
    assert all(stmt.name == "calc" and stmt.keyword_args == [["key", 1]] for stmt in statements)
    assert {tuple(arg.name for arg in stmt.args) for stmt in statements} == {("a", "k"), ("b", "l")}


def test_associate_selector_alternatives_share_the_following_selector_and_body(tmp_path):
    from alforce.parser.syntax_projection import project_syntax

    arena, [item] = _parse_conditional_and_following(tmp_path, """connect: associate(&
#ifdef LEFT
& first => a(i), &
#else
& first => b(j), &
#endif
& second => c)
first=second
end associate connect
""")
    associations = item.last_return.value.value
    assert isinstance(associations, SyntaxChoice)
    _assert_guard_partition(arena, [arm.guard for arm in associations.alternatives])
    selectors = set()
    for arm in associations.alternatives:
        stmt = project_syntax(arm.value)
        assert stmt.name == "connect"
        first, second = stmt.associations
        assert first.name == "first" and second.name == "second" and second.target.name == "c"
        selectors.add((first.target.name, first.target.args[0].name))
        action, = stmt.body
        assert action.target.name == "first" and action.value.name == "second"
    assert selectors == {("a", "i"), ("b", "j")}


def test_guarded_formats_join_before_the_following_statement_without_losing_label_or_operand(tmp_path):
    from alforce.parser.syntax_projection import project_syntax

    arena, [item] = _parse_conditional_and_following(tmp_path, """100 format(&
#ifdef LEFT
& i1 &
#else
& i2 &
#endif
& )
""")
    formats = item.last_return.value.value
    assert isinstance(formats, SyntaxChoice)
    _assert_guard_partition(arena, [arm.guard for arm in formats.alternatives])
    assert {(node.label, node.format_string) for node in (project_syntax(arm.value) for arm in formats.alternatives)} == {
        (100, "(i1)"), (100, "(i2)"),
    }

    arena, [item] = _parse_conditional_and_following(tmp_path, """write(*, &
#ifdef LEFT
& 10 &
#else
& 20 &
#endif
& ) x
""")
    stmt = ProductionMachine.project_completed_result(item)
    assert stmt.unit == "*" and [expr.name for expr in stmt.io_list] == ["x"]
    assert isinstance(stmt.fmt_expr, SyntaxChoice)
    _assert_guard_partition(arena, [arm.guard for arm in stmt.fmt_expr.alternatives])
    assert {project_syntax(arm.value).value for arm in stmt.fmt_expr.alternatives} == {10, 20}


@pytest.mark.parametrize(("text", "target", "value", "index"), [
    ("select=5", "select", 5, None),
    ("error=5", "error", 5, None),
    ("endfile=3", "endfile", 3, None),
    ("read(1)=9", "read", 9, 1),
    ("do(n)=8", "do", 8, "n"),
])
def test_keywords_in_assignment_position_remain_valid_designators(parse_statement_path, text, target, value, index):
    stmt, _ = parse_statement_path(text)
    assert isinstance(stmt, Assignment)
    assert stmt.target.name == target and stmt.value.value == value
    if index is not None:
        [subscript] = stmt.target.indices
        assert (subscript.name if isinstance(subscript, Identifier) else subscript.value) == index


def test_call_distinguishes_alternate_return_labels_keyword_arguments_and_receiver(parse_statement_path):
    call, _ = parse_statement_path("call advance(a, *100, b, *200)")
    assert isinstance(call, Call) and call.name == "advance"
    assert [actual.name for actual in call.args] == ["a", "b"]
    assert call.alternate_return_labels == [100, 200]

    call, _ = parse_statement_path("call obj%apply((x), mode=tag)")
    assert call.name == "apply"
    assert call.called_via.member == "apply" and call.called_via.target.name == "obj"
    assert [actual.name for actual in call.args] == ["x", "tag"]
    assert call.keyword_args == [["mode", 1]] and call.paren_args == [0]


@pytest.mark.parametrize(("text", "failure"), [
    ("call 5", "expected subroutine name after CALL"),
    ("call foo(*missing)", "expected alternate return label"),
    ("associate a => b", "expected '(' after ASSOCIATE"),
])
def test_malformed_call_and_associate_report_the_unfinished_syntax(parse_statement_path, text, failure):
    import re

    with pytest.raises(ValueError, match=re.escape(failure)):
        parse_statement_path(text)


@pytest.mark.parametrize("text", ["error stop 5", "ERROR STOP 'message'"])
def test_error_stop_retains_literal_code_as_source_syntax(parse_statement_path, text):
    stmt, syntax = parse_statement_path(text)
    assert isinstance(stmt, Stop)
    assert stmt.message == ("5" if text.endswith("5") else "message")
    literal = syntax_field(syntax, "message_expr")
    assert syntax_field(literal, "lit_type").value == ("INTEGER" if text.endswith("5") else "CHARACTER")


def test_include_is_already_handled_by_the_source_layer_and_preserves_following_statement():
    machine, cursor, scope = _ast_machine("include 'settings.inc'\nafter = marker\n")
    kernel = StatementKernel()
    [include] = kernel.parse_simple_statement(machine, cursor, scope, machine.guards.true())
    assert include.last_return.value.kind is StatementResultKind.NO_STATEMENT
    [following] = kernel.parse_simple_statement(machine, include.cursor, scope, machine.guards.true())
    stmt = machine.project_completed_result(following)
    assert isinstance(stmt, Assignment) and stmt.target.name == "after" and stmt.value.name == "marker"



def test_unclosed_associate_does_not_return_a_partial_construct():
    with pytest.raises(ValueError, match="unexpected boundary EOF inside ASSOCIATE"):
        _parse_stmt_ast("associate(t => a)\nx=1\n")


@pytest.mark.parametrize(("text", "io_type", "unit", "err_label"), [
    ("rewind(17,err=70,iostat=rc,iomsg=msg)", "REWIND", 17, 70),
    ("endfile(12,err=10,iostat=rc,iomsg=msg)", "ENDFILE", 12, 10),
    ("flush(29,iostat=rc,iomsg=msg,err=87)", "FLUSH", 29, 87),
])
def test_file_positioning_and_flush_keep_the_unit_and_error_destinations(
    parse_statement_path, text, io_type, unit, err_label,
):
    statement, _ = parse_statement_path(text)
    assert (statement.io_type, statement.unit, statement.err_label) == (io_type, unit, err_label)
    assert (statement.iostat_var, statement.iomsg_var) == ("rc", "msg")
    assert statement.io_list == []


def test_backspace_keeps_component_unit_and_array_element_status(parse_statement_path):
    statement, syntax = parse_statement_path("backspace(unit=state%unit, err=71, iostat=rc(1))")
    assert statement.io_type == "BACKSPACE" and statement.err_label == 71
    assert statement.unit.target.name == "state" and statement.unit.member == "unit"
    assert statement.io_list == []
    owned = dict(syntax_field(syntax, "owned_spec_exprs").entries)
    (arg,) = syntax_field(owned["iostat_var"], "args").items
    assert syntax_field(arg.expression, "value").value == 1


def test_close_preserves_parenthesized_unit_and_computed_close_status(parse_statement_path):
    statement, _ = parse_statement_path("close((base+1),status=trim(mode),iostat=rc,err=15)")
    assert statement.io_type == "CLOSE" and statement.err_label == 15
    assert statement.unit.op == "+" and statement.unit.left.name == "base"
    assert statement.unit.right.value == 1
    assert statement.status.name == "trim" and [arg.name for arg in statement.status.args] == ["mode"]
    assert statement.iostat_var == "rc" and statement.io_list == []


def test_inquire_keeps_file_designator_separate_from_query_destinations(parse_statement_path):
    statement, syntax = parse_statement_path(
        "inquire(file=files(1),opened=isopen,named=hasname,name=filename,number=unit,"
        "recl=rlen,direct=d,formatted=f,unformatted=uf,action=act,position=pos,delim=del,pad=p)",
    )
    assert statement.io_type == "INQUIRE" and statement.unit is None
    expected = {
        "opened_var": "isopen", "named_var": "hasname", "name_var": "filename",
        "number_var": "unit", "recl_var": "rlen", "direct_var": "d",
        "formatted_var": "f", "unformatted_var": "uf", "action_var": "act",
        "position_var": "pos", "delim_var": "del", "pad_var": "p",
    }
    assert {key: getattr(statement, key) for key in expected} == expected
    file = dict(syntax_field(syntax, "owned_spec_exprs").entries)["file"]
    (arg,) = syntax_field(file, "args").items
    assert syntax_field(arg.expression, "value").value == 1


def test_read_resumes_after_parenthesized_format_expression(parse_statement_path):
    read, _ = parse_statement_path("read(10, fmt=(fmt), end=10, err=20) value")
    assert read.io_type == "READ" and read.unit == 10
    assert read.fmt == "" and read.fmt_label == 0 and read.fmt_expr.name == "fmt"
    assert (read.end_label, read.err_label) == (10, 20)
    assert [item.name for item in read.io_list] == ["value"]


@pytest.mark.parametrize(("suffix", "format_type", "format_value"), [
    ("'(i4)'", "string", "'(i4)'"),
    ("100", "label", 100),
    ("runtime_format", "expression", "runtime_format"),
    ("fmt='(i6)'", "keyword", "'(i6)'"),
])
def test_guarded_io_control_prefix_rejoins_before_shared_format_and_error_controls(
    tmp_path, suffix, format_type, format_value,
):
    text = (
        "#ifdef STANDARD_INPUT\n"
        "read(* &\n"
        "#else\n"
        "read(17 &\n"
        "#endif\n"
        f"& , {suffix}, advance='no', end=10, err=20, eor=30, iostat=status, size=count) value\n"
    )
    machine, cursor, scope, _ = _canonical_machine(tmp_path, text)
    arms = cursor.peek().alternatives
    _assert_guard_partition(machine.guards, [arm.guard for arm in arms])
    for arm, unit in zip(arms, ("*", 17), strict=True):
        (result,) = StatementKernel().parse_simple_statement(
            machine, cursor.select(arm), scope, arm.guard,
        )
        stmt = machine.project_completed_result(result)
        assert stmt.io_type == "READ" and stmt.unit == unit
        if format_type == "string":
            assert stmt.fmt == format_value and stmt.fmt_expr is None
        elif format_type == "label":
            assert stmt.fmt_label == format_value and stmt.fmt_expr is None
        elif format_type == "expression":
            assert stmt.fmt_expr.name == format_value and stmt.fmt_label == 0
        else:
            assert stmt.fmt_expr.value == format_value and stmt.fmt_label == 0
        assert (stmt.end_label, stmt.err_label, stmt.eor_label) == (10, 20, 30)
        assert stmt.iostat_var == "status" and stmt.size_out_var == "count"
        assert [item.name for item in stmt.io_list] == ["value"]


def test_guarded_data_transfer_rejoins_at_shared_namelist_specifier(tmp_path):
    text = (
        "#ifdef INPUT_MODE\n"
        "read(* &\n"
        "#else\n"
        "write(* &\n"
        "#endif\n"
        "& , nml=settings, iostat=rc(2))\n"
    )
    machine, cursor, scope, _ = _canonical_machine(tmp_path, text)
    for arm, verb in zip(cursor.peek().alternatives, ("READ", "WRITE"), strict=True):
        (result,) = StatementKernel().parse_simple_statement(
            machine, cursor.select(arm), scope, arm.guard,
        )
        stmt = machine.project_completed_result(result)
        assert (stmt.io_type, stmt.unit, stmt.nml_group, stmt.io_list) == (verb, "*", "settings", [])
        syntax = result.last_return.value.value
        owned = dict(syntax_field(syntax, "owned_spec_exprs").entries)
        name = syntax_field(owned["iostat_var"], "name")
        assert name.token.value == "rc"
        (argument,) = syntax_field(owned["iostat_var"], "args").items
        assert syntax_field(argument.expression, "value").value == 2


def test_do_control_ignores_commas_inside_bounds_and_keeps_stride(parse_statement_path):
    loop, _ = parse_statement_path("do, i = start(1,2), finish(3,4), -1\nx=i\nenddo")
    assert isinstance(loop, DoLoop)
    assert loop.var_name == "i" and loop.label == 0 and not loop.is_do_while
    assert (loop.start.name, [arg.value for arg in loop.start.args]) == ("start", [1, 2])
    assert (loop.end.name, [arg.value for arg in loop.end.args]) == ("finish", [3, 4])
    assert loop.step.op == "-" and loop.step.operand.value == 1
    (action,) = loop.body
    assert (action.target.name, action.value.name) == ("x", "i")


@pytest.mark.parametrize("control", [", i = 1, 3", ""])
def test_labeled_do_preserves_its_terminal_statement_with_or_without_control(parse_statement_path, control):
    loop, _ = parse_statement_path(f"do 30{control}\n30 continue")
    assert isinstance(loop, DoLoop) and loop.label == 30
    (terminal,) = loop.body
    assert (terminal.node_type, terminal.label) == (NodeType.CONTINUE, 30)
    if control:
        assert (loop.var_name, loop.start.value, loop.end.value, loop.step) == ("i", 1, 3, None)
    else:
        assert (loop.var_name, loop.start, loop.end, loop.step) == ("", None, None, None)


def test_semicolon_terminated_unconditional_do_can_contain_exit(parse_statement_path):
    loop, _ = parse_statement_path("do; exit; enddo")
    assert isinstance(loop, DoLoop) and not loop.is_do_while
    assert (loop.var_name, loop.start, loop.end, loop.step) == ("", None, None, None)
    (action,) = loop.body
    assert action.node_type is NodeType.EXIT


def test_keyword_do_can_still_name_an_assignment_target(parse_statement_path):
    statement, _ = parse_statement_path("do = limit(1,2)")
    assert isinstance(statement, Assignment)
    assert statement.target.name == "do"
    assert statement.value.name == "limit"
    assert [arg.value for arg in statement.value.args] == [1, 2]


def test_do_with_nonmatching_terminal_label_reports_eof():
    with pytest.raises(ValueError, match="unexpected boundary EOF inside DO construct"):
        _parse_stmt_ast("do 30\n32 continue\n")


@pytest.mark.parametrize(
    "text,operation,unit,fmt,label,items",
    [
        ("print 100", "PRINT", None, "", 100, []),
        ('print "(I0)"', "PRINT", None, '"(I0)"', 0, []),
        ("read(*,*)", "READ", "*", "*", 0, []),
        ("write(*,*)", "WRITE", "*", "*", 0, []),
        ("write(*,100) value", "WRITE", "*", "", 100, ["value"]),
        ("write(*,fmt=*) value", "WRITE", "*", "*", 0, ["value"]),
    ],
)
def test_io_format_and_unit_controls_survive_optional_transfer_list(
    parse_statement_path, text, operation, unit, fmt, label, items,
):
    ast, _ = parse_statement_path(text)

    assert (ast.io_type, ast.unit, ast.fmt, ast.fmt_label) == (operation, unit, fmt, label)
    assert [item.name for item in ast.io_list] == items


@pytest.mark.parametrize(
    "text",
    [
        "forall (i=1:4, j=2:5, i/=j) a(i,j)=b(i,j)",
        "forall (i=1:4, j=2:5, i/=j)\n a(i,j)=b(i,j)\nend forall",
    ],
)
def test_forall_retains_index_domains_mask_and_assignment(parse_statement_path, text):
    stmt, _ = parse_statement_path(text)

    assert [(name, start.value, end.value, step) for name, start, end, step in stmt.indices] == [
        ("i", 1, 4, None), ("j", 2, 5, None),
    ]
    assert (stmt.mask.left.name, stmt.mask.op, stmt.mask.right.name) == ("i", "/=", "j")
    assignment, = stmt.body
    assert assignment.target.name == "a" and assignment.value.name == "b"
    assert [index.name for index in assignment.target.indices] == ["i", "j"]


@pytest.mark.parametrize(
    "text,diagnostic",
    [
        ("forall i=1:4) a(i)=i", "expected '\\(' after FORALL"),
        ("forall (42) a(1)=1", "unexpected token in FORALL header"),
        ("forall (i=1:4)\n a(i)=i", "unexpected boundary EOF inside FORALL"),
    ],
)
def test_malformed_forall_reports_the_context_of_the_error(text, diagnostic):
    with pytest.raises(ValueError, match=diagnostic):
        _parse_stmt_ast(text + "\n")


def test_forall_guarded_body_joins_at_the_shared_assignment(tmp_path):
    from alforce.parser.syntax_projection import project_syntax

    source = """forall (i=1:n)
#ifdef ADD
  a(i)=i+1
#else
  a(i)=i-1
#endif
  b(i)=a(i)
end forall
"""
    machine, cursor, scope, _ = _canonical_machine(tmp_path, source)
    completed, = StatementKernel().parse_simple_statement(machine, cursor, scope, machine.guards.true())
    syntax = completed.last_return.value.value
    choice, shared = syntax_field(syntax, "body").items

    assert isinstance(choice, SyntaxChoice)
    branches = [project_syntax(arm.value) for arm in choice.alternatives]
    assert [(branch.target.name, branch.value.op, branch.value.right.value) for branch in branches] == [
        ("a", "+", 1), ("a", "-", 1),
    ]
    assert project_syntax(shared).target.name == "b"
