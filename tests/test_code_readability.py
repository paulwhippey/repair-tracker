"""The code stays readable: every module, class and function says what it is for, and names are
words a person can read.

The README promises that "the design favours clear, readable code over cleverness". These tests
keep that promise from slipping, by failing when new code does not meet two plain rules:

1. Every module, class and function (including every method) has a docstring that says what it
   does. A function defined inside another function is exempt, because the surrounding code
   explains it.
2. Every variable, parameter and loop name is at least three characters long, so that nobody
   has to guess what `m` or `fd` stands for. The few exceptions are named below.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE_FILES = sorted(
    [*ROOT.glob("repair_tracker/*.py"), *ROOT.glob("scripts/*.py"), ROOT / "deploy/smart-check.py"]
)

# Short names that are allowed, and why.
ALLOWED_SHORT_NAMES = {
    "_",  # the usual name for a value that is deliberately not used
    "db",  # a database connection, used in hundreds of places and never ambiguous in this project
    "OK",  # a status level, written in capitals like the others (OK, WARN, ERROR, INFO)
}


def parse(path):
    """The syntax tree of a source file."""
    return ast.parse(path.read_text())


def needs_docstring(tree):
    """Yield every module-level function, class and method, which must have a docstring.
    Functions defined inside other functions are skipped."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.Module)):
            for child in node.body if hasattr(node, "body") else []:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    yield child


def defined_names(tree):
    """Yield (line, name) for every name the code creates: variables, parameters, loop and
    comprehension names, `as` names and imports renamed with `as`."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.lineno, node.id
        elif isinstance(node, ast.arg):
            yield node.lineno, node.arg
        elif isinstance(node, ast.ExceptHandler) and node.name:
            yield node.lineno, node.name
        elif isinstance(node, ast.alias) and node.asname:
            yield getattr(node, "lineno", 0), node.asname
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.lineno, node.name


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_every_module_class_and_function_has_a_docstring(path):
    tree = parse(path)
    missing = []
    if not ast.get_docstring(tree):
        missing.append("the module")
    for node in needs_docstring(tree):
        if not ast.get_docstring(node):
            missing.append(f"{node.name} (line {node.lineno})")
    assert not missing, f"{path.name} needs a docstring for: {', '.join(missing)}"


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_names_are_at_least_three_characters(path):
    short = sorted(
        {
            (line, name)
            for line, name in defined_names(parse(path))
            if len(name) < 3 and name not in ALLOWED_SHORT_NAMES
        }
    )
    assert not short, f"{path.name} has names that are too short to read: {short}"


def test_the_checks_notice_what_they_are_meant_to_notice():
    """The checks above would pass quietly if they were broken, so run them on code that is
    known to be bad."""
    bad = ast.parse(
        "def f(m):\n"
        '    """Fine."""\n'
        "    x = 1\n"
        "    return [y for y in m]\n"
        "\n"
        "class A:\n"
        "    def go(self):\n"
        "        def inner():\n"
        "            pass\n"
    )
    missing = [node.name for node in needs_docstring(bad) if not ast.get_docstring(node)]
    assert missing == ["A", "go"]  # f has one, and inner is exempt
    short = {name for _, name in defined_names(bad) if len(name) < 3}
    assert short == {"f", "m", "x", "y", "A", "go"}  # function and class names count too


@pytest.mark.parametrize("path", SOURCE_FILES, ids=lambda path: str(path.relative_to(ROOT)))
def test_docstrings_are_brief(path):
    """Docstrings say what a thing does in a line or two. No more than 4 lines, no essays."""
    tree = parse(path)
    long = [
        f"{node.name} ({len(ast.get_docstring(node).splitlines())} lines)"
        for node in needs_docstring(tree)
        if ast.get_docstring(node) and len(ast.get_docstring(node).splitlines()) > 4
    ]
    assert not long, f"{path.name} has docstrings that are too long: {long}"
