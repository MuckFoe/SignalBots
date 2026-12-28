"""Google Sheet client for the festival plan (Sheets REST v4).

Signed in as the operator's Google account: an authorized-user token file
(client id, client secret, refresh token) written by google_login.py.
Cell references use A1 notation with a quoted tab name, e.g. 'Samstag'!E5.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional, Protocol, Tuple

import requests
from google.auth.exceptions import GoogleAuthError, RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.credentials import Credentials

SCOPE = "https://www.googleapis.com/auth/spreadsheets"
API = "https://sheets.googleapis.com/v4/spreadsheets"
TIMEOUT = 30


class SheetError(Exception):
    """The plan could not be reached, read or written."""


class SheetAuthError(SheetError):
    """Google refused the sign-in; run google_login.py again."""


class SheetClient(Protocol):
    def read_all(self) -> Dict[str, List[List[str]]]: ...
    def read_cells(self, refs: List[str]) -> Dict[str, str]: ...
    def write_cells(self, values: Dict[str, str]) -> None: ...


# --- A1 notation -------------------------------------------------------------

def quote_tab(tab: str) -> str:
    return "'" + tab.replace("'", "''") + "'"


def column_letters(col: int) -> str:
    """1-based column number -> letters (1 -> A, 27 -> AA)."""
    letters = ""
    while col > 0:
        col, rem = divmod(col - 1, 26)
        letters = chr(ord("A") + rem) + letters
    return letters


def cell_ref(tab: str, row: int, col: int) -> str:
    """1-based row and column -> 'Tab'!E5."""
    return f"{quote_tab(tab)}!{column_letters(col)}{row}"


_REF = re.compile(r"^(?:'((?:[^']|'')*)'|([^'!]+))!([A-Za-z]+)(\d+)$")


def parse_ref(ref: str) -> Tuple[str, int, int]:
    """'Tab'!E5 (or Tab!E5) -> (tab, row, col), 1-based."""
    m = _REF.match(ref.strip())
    if not m:
        raise ValueError(f"not a cell reference: {ref!r}")
    tab = m.group(1).replace("''", "'") if m.group(1) is not None else m.group(2)
    col = 0
    for ch in m.group(3).upper():
        col = col * 26 + (ord(ch) - ord("A") + 1)
    return tab, int(m.group(4)), col


# --- Google client -----------------------------------------------------------

class GoogleSheetClient:
    def __init__(self, sheet_id: str, token_file: str) -> None:
        self.sheet_id = sheet_id
        self.token_file = token_file
        self._session: Optional[AuthorizedSession] = None

    def _get_session(self) -> AuthorizedSession:
        if self._session is None:
            try:
                creds = Credentials.from_authorized_user_file(
                    self.token_file, scopes=[SCOPE])
            except (OSError, ValueError) as exc:
                raise SheetAuthError(f"cannot load Google token: {exc}") from exc
            self._session = AuthorizedSession(creds)
        return self._session

    def _call(self, method: str, path: str, **kwargs) -> dict:
        session = self._get_session()
        url = f"{API}/{self.sheet_id}{path}"
        try:
            resp = getattr(session, method)(url, timeout=TIMEOUT, **kwargs)
        except RefreshError as exc:
            raise SheetAuthError(f"Google refused the token refresh: {exc}") from exc
        except (requests.RequestException, TransportError, GoogleAuthError, OSError) as exc:
            raise SheetError(f"Google Sheets unreachable: {exc}") from exc
        if resp.status_code // 100 != 2:
            raise SheetError(
                f"Google Sheets {method.upper()} {path or '/'} -> "
                f"{resp.status_code}: {str(resp.text)[:300]}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise SheetError(f"Google Sheets sent no JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise SheetError("Google Sheets sent unexpected JSON")
        return data

    def _batch_get(self, ranges: List[str]) -> List[List[List[str]]]:
        data = self._call("get", "/values:batchGet", params={
            "ranges": ranges,
            "valueRenderOption": "FORMATTED_VALUE",
            "majorDimension": "ROWS",
        })
        value_ranges = data.get("valueRanges", [])
        if len(value_ranges) != len(ranges):
            raise SheetError("Google Sheets returned the wrong number of ranges")
        return [[[str(c) for c in row] for row in vr.get("values", [])]
                for vr in value_ranges]

    def read_all(self) -> Dict[str, List[List[str]]]:
        meta = self._call("get", "", params={"fields": "sheets.properties.title"})
        titles = [s.get("properties", {}).get("title", "")
                  for s in meta.get("sheets", [])]
        if not titles:
            return {}
        values = self._batch_get([quote_tab(t) for t in titles])
        return dict(zip(titles, values))

    def read_cells(self, refs: List[str]) -> Dict[str, str]:
        if not refs:
            return {}
        values = self._batch_get(list(refs))
        return {ref: (rows[0][0] if rows and rows[0] else "")
                for ref, rows in zip(refs, values)}

    def write_cells(self, values: Dict[str, str]) -> None:
        if not values:
            return
        self._call("post", "/values:batchUpdate", json={
            "valueInputOption": "RAW",
            "data": [{"range": ref, "values": [[value]]}
                     for ref, value in values.items()],
        })
