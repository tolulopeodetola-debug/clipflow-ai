import unittest
import io
from zipfile import ZipFile

import test_operator
from app.services.source_registry import canonical


class SourceTests(unittest.TestCase):
    setUp = test_operator.OperatorTests.setUp

    def test_links_are_normalized_and_isolated(self):
        response = self.api.post("http://testserver/api/v1/sources/links", json={"links": [
            "https://youtu.be/abcdefghijk?token=secret", "bad",
            "https://www.youtube.com/watch?v=abcdefghijk", "https://drive.google.com/file/d/abcdefghijk/view"
        ], "creator":"Creator", "niche":"Test"})
        rows = response.json()["rows"]
        self.assertEqual([x["status"] for x in rows], ["blocked","invalid","duplicate","blocked"])
        self.assertNotIn("secret", response.text)
        self.assertEqual(rows[2]["duplicate_of"], rows[0]["id"])
        path = f"http://testserver/api/v1/sources/{rows[0]['id']}/video/{self.video_id}"
        self.assertEqual(self.api.put(path).json()["status"], "linked")
        self.assertEqual(self.api.put(path).status_code, 409)
        self.assertEqual(self.api.get("http://testserver/api/v1/sources?creator=crea").json()["total"], 3)

    def test_excel_literal_cells_and_bad_row(self):
        data = io.BytesIO()
        with ZipFile(data, "w") as archive:
            archive.writestr("xl/sharedStrings.xml", "<sst><si><t>https://x.com/name/status/123</t></si></sst>")
            archive.writestr("xl/worksheets/sheet1.xml", """<worksheet><sheetData>
            <row r="1"><c r="A1" t="inlineStr"><is><t>URL</t></is></c></row>
            <row r="3"><c r="A3"><f>1+2</f></c></row>
            <row r="4"><c r="A4" t="s"><v>0</v></c></row>
            </sheetData></worksheet>""")
        result = self.api.post("http://testserver/api/v1/sources/excel", files={"file": ("test.xlsx",data.getvalue())})
        self.assertEqual([(row["row"], row["status"]) for row in result.json()["rows"]],
                         [(3, "invalid"), (4, "blocked")])

    def test_invalid_workbook_and_untrusted_hosts(self):
        self.assertEqual(self.api.post("http://testserver/api/v1/sources/excel", files={"file":("bad.xlsx", b"bad")}).status_code, 422)
        for url in ["https://youtube.com.evil/watch?v=abcdefghijk", "http://localhost/",
                    "https://username:password@youtu.be/abcdefghijk"]:
            with self.assertRaises(ValueError):
                canonical(url)

    def test_existing_upload_index_is_repeatable(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from sqlalchemy import select
        from app.models import SourceEntry
        from scripts.index_uploads import index_uploads
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "test.mp4").write_bytes(b"a" * 100)
            self.assertEqual(index_uploads(self.db, root)["indexed"], 1)
            self.assertIsNone(self.db.scalar(select(SourceEntry)))
            self.assertEqual(index_uploads(self.db, root, apply=True)["indexed"], 1)
            self.assertEqual(index_uploads(self.db, root, apply=True)["indexed"], 0)
