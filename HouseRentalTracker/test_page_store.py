"""Spec 014 FR21: the bot keeps the last read page text (no HTML) per listing."""
import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
import unittest

import page_store as ps
import scope_migration
from llm_extract import page_text
from storage import Storage

A, B = "chatA", "chatB"
TAG = re.compile(r"<\s*/?\s*[A-Za-z][^<>]*>")


def _listing(conn, scope, label="Haus 1"):
    cur = conn.execute(
        "INSERT INTO listings (scope_id, label, url, adapter_id, check_in, check_out) "
        "VALUES (?, ?, 'http://x', 'a', '2027-01-01', '2027-01-08')",
        (scope, label),
    )
    conn.commit()
    return cur.lastrowid


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PageStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "t.db")
        Storage(self.path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        ps.ensure_schema(self.conn)
        ps.ensure_schema(self.conn)  # idempotent
        self.lid = _listing(self.conn, A)

    def tearDown(self):
        self.conn.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    def all_texts(self):
        return [r[0] for r in self.conn.execute("SELECT page_text FROM listing_page")]

    def test_keep_then_get(self):
        text = page_text("<html><title>Chalet</title><body><p>Sauna und Skiraum</p></body></html>")
        self.assertTrue(ps.keep(self.conn, A, self.lid, text, "2026-12-29T03:00"))
        kept = ps.get(self.conn, A, self.lid)
        self.assertIsInstance(kept, ps.KeptPage)
        self.assertEqual(kept.listing_id, self.lid)
        self.assertEqual(kept.text, text)
        self.assertEqual(kept.text_hash, _sha(text))
        self.assertEqual(kept.read_at, "2026-12-29T03:00")

    def test_get_none_and_other_chat(self):
        self.assertIsNone(ps.get(self.conn, A, self.lid))
        ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nSauna", "t1")
        self.assertIsNone(ps.get(self.conn, B, self.lid))

    def test_newer_text_replaces_and_same_text_is_no_change(self):
        ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nalt", "t1")
        self.assertTrue(ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nneu mit Sauna", "t2"))
        kept = ps.get(self.conn, A, self.lid)
        self.assertEqual((kept.text, kept.text_hash), ("PAGE TEXT:\nneu mit Sauna", _sha("PAGE TEXT:\nneu mit Sauna")))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM listing_page").fetchone()[0], 1)
        self.assertFalse(ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nneu mit Sauna", "t3"))
        self.assertEqual(ps.get(self.conn, A, self.lid).text, "PAGE TEXT:\nneu mit Sauna")

    def test_no_html_is_ever_stored(self):
        raw = (
            "<!DOCTYPE html><html><head><style>p{color:red}</style>"
            "<script>var x = 1;</script></head><body><!-- c --><div class='a'>"
            "<p>Sauna</p><br/>Haustiere <b>nicht</b> erlaubt</div></body></html>"
        )
        self.assertTrue(ps.keep(self.conn, A, self.lid, raw, "t1"))
        kept = ps.get(self.conn, A, self.lid)
        for text in self.all_texts():
            self.assertIsNone(TAG.search(text), text)
        self.assertIn("Sauna", kept.text)
        self.assertIn("nicht", kept.text)
        self.assertNotIn("var x", kept.text)
        self.assertNotIn("color:red", kept.text)
        self.assertEqual(kept.text_hash, _sha(kept.text))

    def test_empty_text_keeps_old_row(self):
        ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nSauna", "t1")
        for empty in ("", "   \n", None, "<html><body></body></html>"):
            self.assertFalse(ps.keep(self.conn, A, self.lid, empty, "t2"))
        kept = ps.get(self.conn, A, self.lid)
        self.assertEqual((kept.text, kept.read_at), ("PAGE TEXT:\nSauna", "t1"))

    def test_empty_text_with_no_row_stores_nothing(self):
        self.assertFalse(ps.keep(self.conn, A, self.lid, "", "t1"))
        self.assertIsNone(ps.get(self.conn, A, self.lid))

    def test_deleting_listing_deletes_row(self):
        other = _listing(self.conn, A, "Haus 2")
        ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nSauna", "t1")
        ps.keep(self.conn, A, other, "PAGE TEXT:\nKamin", "t1")
        self.conn.execute("DELETE FROM listings WHERE id = ?", (self.lid,))
        self.conn.commit()
        self.assertIsNone(ps.get(self.conn, A, self.lid))
        self.assertEqual(ps.get(self.conn, A, other).text, "PAGE TEXT:\nKamin")

    def test_scope_move_keeps_page(self):
        ps.keep(self.conn, A, self.lid, "PAGE TEXT:\nSauna", "t1")
        spec = scope_migration.MigrationSpec(
            scope_tables=("listings", "listing_page"), transient_tables=(), person_columns=()
        )
        scope_migration.move_scope(self.conn, spec, A, B, None, None)
        self.conn.commit()
        self.assertIsNone(ps.get(self.conn, A, self.lid))
        self.assertEqual(ps.get(self.conn, B, self.lid).text, "PAGE TEXT:\nSauna")


if __name__ == "__main__":
    unittest.main()
