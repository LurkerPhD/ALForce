#!/usr/bin/env python3
"""Quick parser test on all test files."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from deepf2c.pipeline_utils import collect_fortran_files
from deepf2c.lexer.lexer import FortranLexer
from deepf2c.parser.parser import FortranParser, ParseError

files = collect_fortran_files(['test/'])
ok = 0
fail = 0
fail_list = []

for f in files:
    with open(f) as fh:
        text = fh.read()
    is_free = f.endswith(('.f90', '.F90', '.f95', '.F95', '.f03', '.F03', '.f08', '.F08'))
    try:
        lexer = FortranLexer(text, f, is_free)
        tokens = lexer.tokenize()
        parser = FortranParser(tokens, f)
        units = parser.parse()
        ok += 1
    except Exception as e:
        fail += 1
        fail_list.append(f"{f}: {str(e)[:60]}")

total = ok + fail
print(f"Total: {total}, OK: {ok} ({100*ok/total:.0f}%), FAIL: {fail}")

if fail_list:
    print("\nFailures:")
    for e in fail_list[:20]:
        print(f"  {e}")
    if len(fail_list) > 20:
        print(f"  ... and {len(fail_list)-20} more")
