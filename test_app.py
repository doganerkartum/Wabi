import io
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from werkzeug.exceptions import Conflict

# Never use developer credentials or the working gallery during test discovery.
with tempfile.TemporaryDirectory() as root, patch.dict(
    os.environ,
    {
        "COSMOS_URI": "",
        "SEED_DEMO_PHOTOS": "false",
        "LUMEN_DB_PATH": str(Path(root) / "test.db"),
    },
):
    import app


def png():
    stream = io.BytesIO()
    Image.new("RGB", (4, 3)).save(stream, "PNG")
    stream.seek(0)
    return stream


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, LUMEN_DB_PATH=str(self.root / "test.db"))
        env.start()
        self.addCleanup(env.stop)
        self.store = app.LocalStore()
        self.store.upload_dir = tmp.name
        backend = patch.object(app, "store", self.store)
        backend.start()
        self.addCleanup(backend.stop)
        app.app.testing = True
        self.client = app.app.test_client()
        self.client.get("/")
        with self.client.session_transaction() as session:
            self.token = session["csrf"]

    def post(self, path, **data):
        return self.client.post(path, data=dict(csrf=self.token, **data))

    def upload(self):
        response = self.post(
            "/upload", title="Ocean", tag="Nature", image=(png(), "sky.png")
        )
        self.assertEqual(response.status_code, 302)
        photo = self.store.list()[0]
        self.path = "/photo/" + photo["id"]
        return photo

    def test_decisions_and_history(self):
        photo = self.upload()
        for version, target in enumerate(["changes", "pending", "approved"]):
            result = self.post(
                self.path + "/review", version=version, status=target, note="A < B"
            )
            self.assertEqual(result.status_code, 302)
        saved = self.store.get(photo["id"])
        self.assertEqual(
            [r["status"] for r in saved["history"]], ["changes", "pending", "approved"]
        )
        self.assertIn(b"A &lt; B", self.client.get(self.path).data)
        self.assertIn(b"1 of 1 approved", self.client.get("/").data)

    def test_invalid_decisions(self):
        self.upload()
        for target in ["pending", "invalid", "changes"]:
            self.post(self.path + "/review", version=0, status=target, note=" ")
        self.assertEqual(self.store.list()[0]["history"], [])

    def test_stale_writes(self):
        original = self.upload()
        self.post(self.path + "/review", version=0, status="approved")
        for action in ["edit", "review", "delete"]:
            self.assertEqual(
                self.post(self.path + "/" + action, version=0).status_code, 409
            )
        with self.assertRaises(Conflict):
            self.store.update(original)
        self.assertEqual(app.status(self.store.list()[0]), "approved")

    def test_search_and_filters(self):
        self.upload()
        self.assertIn(
            b"Ocean", self.client.get("/?q=oCE&tag=Nature&status=pending").data
        )
        for query in ["q=river", "tag=Travel", "status=approved"]:
            self.assertIn(b"No matches", self.client.get("/?" + query).data)

    def test_new_artwork_reopens_review(self):
        old = self.upload()
        self.post(self.path + "/review", status="approved", version=0)
        self.post(
            self.path + "/edit", title="Ocean", version=1, image=(png(), "new.png")
        )
        updated = self.store.get(old["id"])
        self.assertEqual(
            [e["status"] for e in updated["history"]], ["approved", "pending"]
        )
        self.assertTrue((self.root / updated["filename"]).exists())
        self.assertFalse((self.root / old["filename"]).exists())

    def test_edit_delete(self):
        photo = self.upload()
        self.post(self.path + "/edit", version=0, title="Wave")
        self.assertIn(b"Wave", self.client.get(self.path).data)
        self.post(self.path + "/delete", version=1)
        self.assertEqual(self.client.get(self.path).status_code, 404)
        self.assertFalse((self.root / photo["filename"]).exists())

    def test_invalid_files(self):
        for file in [
            (io.BytesIO(b"fake"), "a.png"),
            (png(), "a.jpg"),
            (png(), "a.svg"),
        ]:
            self.assertEqual(
                self.post("/upload", title="x", image=file).status_code, 400
            )
        self.assertFalse(self.store.list())

    def test_csrf(self):
        self.upload()
        self.assertEqual(
            self.client.post(self.path + "/delete", data={"version": "0"}).status_code,
            400,
        )
        self.assertEqual(len(self.store.list()), 1)

    def test_storage_failure_cleans_file(self):
        with patch.object(
            self.store, "create", side_effect=RuntimeError
        ), self.assertRaises(RuntimeError):
            self.upload()
        self.assertFalse(list(self.root.glob("*.png")))

    def test_legacy_database(self):
        path = self.root / "legacy.db"
        db = sqlite3.connect(path)
        db.execute(
            "CREATE TABLE photos(id TEXT PRIMARY KEY,title TEXT,description TEXT,tag TEXT,image_url TEXT,filename TEXT,created_at TEXT)"
        )
        db.execute(
            "INSERT INTO photos VALUES ('old','Legacy','','art','/a',NULL,'2025')"
        )
        db.commit()
        db.close()
        with patch.dict(os.environ, LUMEN_DB_PATH=str(path)):
            app.LocalStore()
            row = app.LocalStore().get("old")
        self.assertEqual(
            (row["title"], row["version"], row["history"]), ("Legacy", 0, [])
        )

    def test_cosmos_conditional_update(self):
        azure = app.AzureStore.__new__(app.AzureStore)
        azure.container = Mock()
        photo = {"id": "old", "_etag": "v1"}
        azure.update(photo)
        args = azure.container.replace_item.call_args.kwargs
        self.assertEqual(args["etag"], "v1")
        self.assertEqual(args["match_condition"], app.MatchConditions.IfNotModified)
        self.assertEqual(photo["version"], 1)
        azure.container.replace_item.side_effect = app.CosmosHttpResponseError(
            status_code=412
        )
        with self.assertRaises(Conflict):
            azure.update(photo)
