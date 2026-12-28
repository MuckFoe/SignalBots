"""Calculator for questions about a listing (spec 012, FR11).

Pure functions chosen by name from a fixed table. The LLM only picks the
operation and the input keys; the arithmetic is done here.
"""
import math
from collections import namedtuple

Operation = namedtuple("Operation", "keys fn")

# keys: (numerator, divisor...) in order; fn takes the values in that order.
OPERATIONS = {
    "price_per_night": Operation(
        ("price_total", "price_nights"), lambda p, n: p / n),
    "price_per_person": Operation(
        ("price_total", "max_guests"), lambda p, g: p / g),
    "price_per_person_per_night": Operation(
        ("price_total", "price_nights", "max_guests"),
        lambda p, n, g: p / n / g),
    "beds_per_guest": Operation(
        ("beds", "max_guests"), lambda b, g: b / g),
}


def required_keys(operation):
    op = OPERATIONS.get(operation)
    if op is None:
        raise ValueError(f"unknown operation: {operation!r}")
    return op.keys


def _number(inputs, key):
    if key not in inputs:
        raise ValueError(f"missing input: {key}")
    v = inputs[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValueError(f"input {key} is not a number: {v!r}")
    if not math.isfinite(v):
        raise ValueError(f"input {key} is not finite")
    return v


def compute(operation, inputs):
    keys = required_keys(operation)
    values = [_number(inputs, k) for k in keys]
    try:
        return OPERATIONS[operation].fn(*values)
    except ZeroDivisionError:
        raise ValueError("division by zero") from None
