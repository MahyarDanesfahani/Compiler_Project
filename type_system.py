"""Type rules of NovaScript+ (Phase 4).

All the rules about "which type is allowed where" are kept in this one file, as
small functions without any side effect. ``semantic.py`` only walks the tree and
asks these functions.
"""
from __future__ import annotations

from typing import Optional

INT, FLOAT, BOOL, CHAR, STRING, VOID = "int", "float", "bool", "char", "string", "void"

# ERROR is not a type of the language. It is the type of an expression that was
# already reported as wrong, so that one mistake does not produce ten messages.
ERROR = "<error>"

NUMERIC = (INT, FLOAT)

ARITHMETIC_OPERATORS = ("+", "-", "*", "/", "%")
RELATIONAL_OPERATORS = ("<", "<=", ">", ">=")
EQUALITY_OPERATORS = ("==", "!=")
LOGICAL_OPERATORS = ("&&", "||")

# Arguments of a call must have exactly the type written in the function
# signature (specification, item 3: "دقیقاً ... یکسان باشد").
# Set this to False to also accept an int argument for a float parameter.
STRICT_ARGUMENT_TYPES = True


def array_of(element_type: str) -> str:
    return element_type + "[]"


def is_array(type_name: str) -> bool:
    return type_name.endswith("[]")


def assignable(target: str, source: str) -> bool:
    """May a value of type ``source`` be stored in a ``target``?

    Same type, or the only automatic conversion of the language: int -> float.
    """
    if ERROR in (target, source):
        return True
    return target == source or needs_conversion(target, source)


def needs_conversion(target: str, source: str) -> bool:
    return target == FLOAT and source == INT


def argument_matches(parameter: str, argument: str) -> bool:
    if ERROR in (parameter, argument):
        return True
    if STRICT_ARGUMENT_TYPES:
        return parameter == argument
    return assignable(parameter, argument)


def binary_result(operator: str, left: str, right: str) -> Optional[str]:
    """Result type of ``left operator right``, or None if it is not allowed."""
    if ERROR in (left, right):
        # do not report again; but the result of a comparison is still known
        return ERROR if operator in ARITHMETIC_OPERATORS else BOOL
    both_numeric = left in NUMERIC and right in NUMERIC
    if operator == "%":
        return INT if left == INT and right == INT else None
    if operator in ARITHMETIC_OPERATORS:
        if not both_numeric:
            return None
        return FLOAT if FLOAT in (left, right) else INT
    if operator in RELATIONAL_OPERATORS:
        return BOOL if both_numeric or left == right == CHAR else None
    if operator in EQUALITY_OPERATORS:
        same_scalar = left == right and left != VOID and not is_array(left)
        return BOOL if both_numeric or same_scalar else None
    if operator in LOGICAL_OPERATORS:
        return BOOL if left == BOOL and right == BOOL else None
    return None


def operand_requirement(operator: str) -> str:
    """Text used in messages: what does this operator need?"""
    if operator == "%":
        return "int and int"
    if operator in ARITHMETIC_OPERATORS:
        return "int/float operands"
    if operator in RELATIONAL_OPERATORS:
        return "two numbers or two chars"
    if operator in EQUALITY_OPERATORS:
        return "two operands of comparable type"
    return "bool and bool"


def unary_result(operator: str, operand: str) -> Optional[str]:
    if operator == "!":
        return BOOL if operand in (BOOL, ERROR) else None
    if operator == "-":
        return operand if operand in (INT, FLOAT, ERROR) else None
    return None
