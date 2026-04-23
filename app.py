"""
LUMEN — Flask Photo Gallery
Azure-ready: uses Cosmos DB for metadata and Blob Storage for image files.
Falls back to local SQLite + local /static/uploads when Azure env vars are absent,
so you can run it locally with zero config.
"""
import os
import uuid
from datetime import datetime
from flask import (
    Flask, render_template, request, redirect, url_for, flash, abort
)
from werkzeug.utils import secure_filename

# ---------- Optional Azure imports (only used when configured) ----------
try:
    from azure.cosmos import CosmosClient, PartitionKey  # type: ignore
except Exception:  # pragma: no cover
    CosmosClient = None

try:
    from azure.storage.blob import BlobServiceClient, ContentSettings  # type: ignore
except Exception:  # pragma: no cover
    BlobServiceClient = None

# ---------- App config ----------
app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "change-me-in-prod")
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp"}

# Azure settings (optional)
COSMOS_URI       = os.environ.get("COSMOS_URI")
COSMOS_KEY       = os.environ.get("COSMOS_KEY")
COSMOS_DB        = os.environ.get("COSMOS_DB", "lumen")
COSMOS_CONTAINER = os.environ.get("COSMOS_CONTAINER", "photos")

BLOB_CONN        = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
BLOB_CONTAINER   = os.environ.get("BLOB_CONTAINER", "photos")

USE_AZURE = bool(COSMOS_URI and COSMOS_KEY and BLOB_CONN and CosmosClient and BlobServiceClient)


def env_flag(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


SEED_DEMO_PHOTOS = env_flag("SEED_DEMO_PHOTOS", True)


# ============================================================
# Storage layer — swap between Azure and local automatically
# ============================================================
class LocalStore:
    """SQLite + filesystem fallback for local dev."""
    def __init__(self):
        import sqlite3
        self.sqlite3 = sqlite3
        self.db_path = os.path.join(app.root_path, "lumen.db")
        self.upload_dir = os.path.join(app.root_path, "static", "uploads")
        os.makedirs(self.upload_dir, exist_ok=True)
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS photos(
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT,
                tag TEXT,
                image_url TEXT NOT NULL,
                filename TEXT,
                created_at TEXT NOT NULL
            )""")
        if SEED_DEMO_PHOTOS:
            self._seed_demo_photos()

    def _conn(self):
        return self.sqlite3.connect(self.db_path)

    def _seed_demo_photos(self):
        """Populate a few tracked sample images for fresh local clones."""
        with self._conn() as c:
            row_count = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
            if row_count:
                return

            demo_photos = [
                {
                    "id": "demo-city-afterglow",
                    "title": "City Afterglow",
                    "description": "Starter gallery image bundled with the project.",
                    "tag": "night",
                    "image_url": "/static/demo/city-afterglow.svg",
                    "filename": None,
                    "created_at": "2026-01-03T20:15:00",
                },
                {
                    "id": "demo-neon-passages",
                    "title": "Neon Passages",
                    "description": "Tracked demo artwork so new local runs are not empty.",
                    "tag": "street",
                    "image_url": "/static/demo/neon-passages.svg",
                    "filename": None,
                    "created_at": "2026-01-02T21:40:00",
                },
                {
                    "id": "demo-drift-horizon",
                    "title": "Drift Horizon",
                    "description": "Example cover art committed for first-run local previews.",
                    "tag": "abstract",
                    "image_url": "/static/demo/drift-horizon.svg",
                    "filename": None,
                    "created_at": "2026-01-01T19:05:00",
                },
            ]

            c.executemany(
                "INSERT INTO photos VALUES (?,?,?,?,?,?,?)",
                [
                    (
                        photo["id"],
                        photo["title"],
                        photo["description"],
                        photo["tag"],
                        photo["image_url"],
                        photo["filename"],
                        photo["created_at"],
                    )
                    for photo in demo_photos
                ],
            )

    def list(self):
        with self._conn() as c:
            rows = c.execute(
                "SELECT id,title,description,tag,image_url,created_at "
                "FROM photos ORDER BY created_at DESC"
            ).fetchall()
        return [dict(zip(["id","title","description","tag","image_url","created_at"], r)) for r in rows]

    def get(self, pid):
        with self._conn() as c:
            r = c.execute(
                "SELECT id,title,description,tag,image_url,filename,created_at "
                "FROM photos WHERE id=?", (pid,)
            ).fetchone()
        if not r: return None
        return dict(zip(["id","title","description","tag","image_url","filename","created_at"], r))

    def save_file(self, file_storage):
        ext = file_storage.filename.rsplit(".", 1)[-1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        path = os.path.join(self.upload_dir, secure_filename(fname))
        file_storage.save(path)
        return f"/static/uploads/{fname}", fname

    def delete_file(self, filename):
        if not filename: return
        path = os.path.join(self.upload_dir, secure_filename(filename))
        if os.path.exists(path):
            os.remove(path)

    def create(self, photo):
        with self._conn() as c:
            c.execute(
                "INSERT INTO photos VALUES (?,?,?,?,?,?,?)",
                (photo["id"], photo["title"], photo["description"], photo["tag"],
                 photo["image_url"], photo["filename"], photo["created_at"])
            )

    def update(self, pid, fields):
        with self._conn() as c:
            c.execute(
                "UPDATE photos SET title=?,description=?,tag=? WHERE id=?",
                (fields["title"], fields["description"], fields["tag"], pid)
            )

    def delete(self, pid):
        photo = self.get(pid)
        if photo:
            self.delete_file(photo.get("filename"))
        with self._conn() as c:
            c.execute("DELETE FROM photos WHERE id=?", (pid,))


class AzureStore:
    """Cosmos DB (metadata) + Blob Storage (files)."""
    def __init__(self):
        client = CosmosClient(COSMOS_URI, COSMOS_KEY)
        db = client.create_database_if_not_exists(COSMOS_DB)
        self.container = db.create_container_if_not_exists(
            id=COSMOS_CONTAINER,
            partition_key=PartitionKey(path="/id"),
        )
        self.blob_service = BlobServiceClient.from_connection_string(BLOB_CONN)
        try:
            self.blob_service.create_container(BLOB_CONTAINER, public_access="blob")
        except Exception:
            pass
        self.blob_container = self.blob_service.get_container_client(BLOB_CONTAINER)

    def list(self):
        items = list(self.container.read_all_items())
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items

    def get(self, pid):
        try:
            return self.container.read_item(item=pid, partition_key=pid)
        except Exception:
            return None

    def save_file(self, file_storage):
        ext = file_storage.filename.rsplit(".", 1)[-1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        blob = self.blob_container.get_blob_client(fname)
        blob.upload_blob(
            file_storage.stream.read(),
            overwrite=True,
            content_settings=ContentSettings(content_type=file_storage.mimetype),
        )
        return blob.url, fname

    def delete_file(self, filename):
        if not filename: return
        try:
            self.blob_container.delete_blob(filename)
        except Exception:
            pass

    def create(self, photo):
        self.container.create_item(photo)

    def update(self, pid, fields):
        item = self.get(pid)
        if not item: return
        item.update(fields)
        self.container.replace_item(item=pid, body=item)

    def delete(self, pid):
        item = self.get(pid)
        if item:
            self.delete_file(item.get("filename"))
            self.container.delete_item(item=pid, partition_key=pid)


store = AzureStore() if USE_AZURE else LocalStore()
print(f"[lumen] storage backend: {'Azure' if USE_AZURE else 'local SQLite + filesystem'}")


def allowed(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[-1].lower() in ALLOWED_EXT


# ============================================================
# Routes — CRUD
# ============================================================
@app.route("/")
def index():
    photos = store.list()
    return render_template("index.html", photos=photos)


@app.route("/photo/<pid>")
def detail(pid):
    photo = store.get(pid)
    if not photo: abort(404)
    return render_template("detail.html", photo=photo)


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        tag = (request.form.get("tag") or "").strip()
        file = request.files.get("image")

        if not title or not file or file.filename == "":
            flash("Title and image are required.", "error")
            return redirect(url_for("upload"))
        if not allowed(file.filename):
            flash("Unsupported file type.", "error")
            return redirect(url_for("upload"))

        url, fname = store.save_file(file)
        photo = {
            "id": uuid.uuid4().hex,
            "title": title,
            "description": description,
            "tag": tag or "untagged",
            "image_url": url,
            "filename": fname,
            "created_at": datetime.utcnow().isoformat(),
        }
        store.create(photo)
        flash("Photo uploaded.", "success")
        return redirect(url_for("index"))
    return render_template("upload.html")


@app.route("/photo/<pid>/edit", methods=["GET", "POST"])
def edit(pid):
    photo = store.get(pid)
    if not photo: abort(404)
    if request.method == "POST":
        store.update(pid, {
            "title": request.form.get("title", "").strip() or photo["title"],
            "description": request.form.get("description", "").strip(),
            "tag": request.form.get("tag", "").strip() or photo.get("tag", "untagged"),
        })
        flash("Photo updated.", "success")
        return redirect(url_for("detail", pid=pid))
    return render_template("edit.html", photo=photo)


@app.route("/photo/<pid>/delete", methods=["POST"])
def delete(pid):
    store.delete(pid)
    flash("Photo deleted.", "success")
    return redirect(url_for("index"))


@app.errorhandler(404)
def not_found(_):
    return render_template("404.html"), 404


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
