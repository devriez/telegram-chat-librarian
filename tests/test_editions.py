"""Synthetic annual ELSTER guides, unpublished pages and scoped retrieval."""

from unittest import TestCase
from unittest.mock import MagicMock, patch

from src.librarian import knowledge
from src.librarian.knowledge import routing, sync


def page(year):
    return (
        f'<meta charset="utf-8"><main><h2>Anleitung zur <abbr>EÜR</abbr> {year}</h2>'
        '<div id="euerHauptvordruck">'
        + "Betriebseinnahmen Betriebsausgaben " * 330
        + "</div></main>"
    ).encode()


class EditionsTests(TestCase):
    def test_edition_identity_and_content(self):
        for code, (title, url) in knowledge.editions().items():
            year = int(title[-4:])
            self.assertTrue(url.endswith(f"_{year}"))
            if year <= 2026:
                self.assertEqual(knowledge.SOURCES[code], (title, url))
            self.assertIn(str(year), sync.extract(page(year), code))
            with self.assertRaises(ValueError):
                sync.extract(page(year - 1), code)
            with self.assertRaises(ValueError):
                sync.extract(page(year)[:300], code)

    def test_unpublished_only_silent_until_first_import(self):
        code = "elster_euer_2027"
        with (
            patch.object(sync, "SOURCES", {}),
            patch.object(sync, "editions", return_value={code: knowledge.editions()[code]}),
            patch.object(sync, "sync_topics", return_value=0),
            patch.object(sync.time, "sleep"),
            patch.object(sync, "request_vectors") as api,
            patch.object(sync, "build_opener") as opener,
            patch.object(sync, "connect") as conn,
        ):
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = (
                '<meta charset="utf-8"><main>Zurück zur Übersicht</main>'.encode()
            )
            db = conn.return_value.__enter__.return_value
            db.execute.return_value = []
            self.assertEqual(sync.sync(), [])
            db.execute.side_effect = [[(code,)], None, None, []]
            self.assertEqual(sync.sync(), [code])
            api.assert_not_called()

    def test_new_edition_uses_public_passages_only(self):
        code = "elster_euer_2027"
        with (
            patch.object(sync, "SOURCES", {}),
            patch.object(sync, "editions", return_value={code: knowledge.editions()[code]}),
            patch.object(sync, "sync_topics", return_value=0),
            patch.object(sync.time, "sleep"),
            patch.object(
                sync, "request_vectors", side_effect=lambda batch, *a, **kw: [[0]] * len(batch)
            ) as api,
            patch.object(sync, "build_opener") as opener,
            patch.object(sync, "connect") as conn,
        ):
            opener.return_value.open.return_value.__enter__.return_value.read.return_value = page(
                2027
            )
            db = conn.return_value.__enter__.return_value
            db.execute.side_effect = [[], None, MagicMock(fetchone=lambda: None), [], None, None]
            self.assertEqual(sync.sync(), [])
            self.assertTrue(
                all(t.startswith("ELSTER – Anleitung zur EÜR 2027") for t in api.call_args.args[0])
            )
            self.assertEqual(db.execute.call_args_list[-2].args[1][0], code)

    def test_only_years_pass_to_public_search(self):
        with patch.object(routing, "search_knowledge", return_value=[]) as search:
            routing.retrieve(None, [71], "Как заполнить EÜR за 2025 и 2026?")
            search.assert_called_once_with([71], (2025, 2026))
        with patch.object(knowledge, "psql", return_value="[]") as sql:
            knowledge.rank(lexical="Betriebsausgaben", years=(2024,))
            self.assertIn("code IN (NULL)", sql.call_args.args[0])
            knowledge.rank(lexical="Betriebsausgaben", years=(2026,))
            self.assertIn("code IN ('elster_euer_2026')", sql.call_args.args[0])
            knowledge.rank(lexical="Betriebsausgaben")
            self.assertIn("ORDER BY code DESC LIMIT 1", sql.call_args.args[0])
