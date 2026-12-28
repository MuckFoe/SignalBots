"""Test doubles shared by the MarstallwacheBot tests (no network)."""
from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List, Optional, Union

from sheets import SheetError, parse_ref

Tabs = Dict[str, List[List[str]]]


class FakeSheet:
    """In-memory SheetClient.

    tabs: tab -> rows of cell strings. Writes are recorded in `writes` and
    applied to the tabs. Set `fail = True` to fail every call, or
    `fail_next(n, error)` to fail the next n calls. `change_after_next_read`
    swaps in new tabs right after the next read_all (the plan changed).
    """

    def __init__(self, tabs: Optional[Tabs] = None) -> None:
        self.tabs: Tabs = copy.deepcopy(tabs or {})
        self.writes: List[Dict[str, str]] = []
        self.calls: List[str] = []
        self.fail = False
        self.error: Exception = SheetError("fake sheet unreachable")
        self._fail_count = 0
        self._next_error: Optional[Exception] = None
        self._pending: List[Tabs] = []

    def fail_next(self, n: int = 1, error: Optional[Exception] = None) -> None:
        self._fail_count = n
        self._next_error = error

    def change_after_next_read(self, tabs: Tabs) -> None:
        self._pending.append(copy.deepcopy(tabs))

    def set_tabs(self, tabs: Tabs) -> None:
        self.tabs = copy.deepcopy(tabs)

    def _maybe_fail(self, name: str) -> None:
        self.calls.append(name)
        if self._fail_count > 0:
            self._fail_count -= 1
            raise self._next_error or self.error
        if self.fail:
            raise self.error

    def read_all(self) -> Tabs:
        self._maybe_fail("read_all")
        result = copy.deepcopy(self.tabs)
        if self._pending:
            self.tabs = self._pending.pop(0)
        return result

    def _cell(self, ref: str) -> str:
        tab, row, col = parse_ref(ref)
        rows = self.tabs.get(tab, [])
        if row - 1 < len(rows) and col - 1 < len(rows[row - 1]):
            return rows[row - 1][col - 1]
        return ""

    def read_cells(self, refs: List[str]) -> Dict[str, str]:
        self._maybe_fail("read_cells")
        return {ref: self._cell(ref) for ref in refs}

    def write_cells(self, values: Dict[str, str]) -> None:
        self._maybe_fail("write_cells")
        self.writes.append(dict(values))
        for ref, value in values.items():
            tab, row, col = parse_ref(ref)
            rows = self.tabs.setdefault(tab, [])
            while len(rows) < row:
                rows.append([])
            cells = rows[row - 1]
            while len(cells) < col:
                cells.append("")
            cells[col - 1] = value


Answer = Union[dict, None, Exception, Callable[[list, dict, str], Optional[dict]]]


class FakeLlm:
    """Stands in for llm.LlmClient: complete_json(messages, schema, name).

    Returns the canned answers in order (a dict, None, or a callable taking
    (messages, schema, name)); an Exception answer is raised. When the
    answers run out it returns None, like a failed local AI call.
    Every call is recorded in `calls` as (messages, schema, name).
    """

    def __init__(self, *answers: Answer) -> None:
        self.answers: List[Answer] = list(answers)
        self.calls: List[tuple] = []

    def add(self, *answers: Answer) -> None:
        self.answers.extend(answers)

    def complete_json(self, messages: list, schema: dict, name: str) -> Optional[dict]:
        self.calls.append((messages, schema, name))
        if not self.answers:
            return None
        answer: Any = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            answer = answer(messages, schema, name)
        return copy.deepcopy(answer)
