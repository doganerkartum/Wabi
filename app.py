"""
LUMEN — Creative Asset Review
Azure-ready: uses Cosmos DB for metadata and Blob Storage for image files.
Falls back to local SQLite + local /static/uploads when Azure env vars are absent,
so you can run it locally with zero config.
"""

import json
import secrets
from collections import Counter
from contextlib import contextmanager, closing
from PIL import Image
from flask import session
from werkzeug.exceptions import Conflict
import os
import uuid
from datetime import datetime, timezone
from flask import Flask, render_template, request, redirect, url_for, flash, abort
from werkzeug.utils import secure_filename

# ---------- Optional Azure imports (only used when configured) ----------
try:
    from azure.core import MatchConditions
    from azure.core.exceptions import ResourceExistsError
    from azure.cosmos.exceptions import (
        CosmosResourceNotFoundError,
        CosmosHttpResponseError,
    )
    from azure.cosmos import CosmosClient, PartitionKey  # type: ignore
except Exception:  # pragma: no cover
    CosmosClient = None

try:
    from azure.storage.blob import BlobServiceClient, ContentSettings  # type: ignore
except Exception:  # pragma: no cover
    BlobServiceClient = None

# ---------- App config ----------
app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", secrets.token_hex(32))
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB
FORMATS = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "gif": "GIF", "webp": "WEBP"}

# Azure settings (optional)
COSMOS_URI = os.environ.get("COSMOS_URI")
COSMOS_KEY = os.environ.get("COSMOS_KEY")
COSMOS_DB = os.environ.get("COSMOS_DB", "lumen")
COSMOS_CONTAINER = os.environ.get("COSMOS_CONTAINER", "photos")

BLOB_CONN = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
BLOB_CONTAINER = os.environ.get("BLOB_CONTAINER", "photos")

USE_AZURE = bool(
    COSMOS_URI and COSMOS_KEY and BLOB_CONN and CosmosClient and BlobServiceClient
)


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
        self.db_path = os.environ.get(
            "LUMEN_DB_PATH", os.path.join(app.root_path, "lumen.db")
        )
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
            c.execute("BEGIN IMMEDIATE")
            columns = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
            if "history" not in columns:
                c.execute(
                    "ALTER TABLE photos ADD COLUMN history TEXT NOT NULL DEFAULT '[]'"
                )
            if "version" not in columns:
                c.execute(
                    "ALTER TABLE photos ADD COLUMN version INTEGER NOT NULL DEFAULT 0"
                )
        if SEED_DEMO_PHOTOS:
            self._seed_demo_photos()

    @contextmanager
    def _conn(self):
        with closing(self.sqlite3.connect(self.db_path)) as db, db:
            db.row_factory = self.sqlite3.Row
            yield db

    def _seed_demo_photos(self):
        """Populate a few tracked sample images for fresh local clones."""
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row_count = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
            if row_count:
                return

            samples = [
                ("Solar Echo", "Landscape", "pending", ""),
                (
                    "Tidal Forms",
                    "Abstract",
                    "approved",
                    "Ready for the campaign cover.",
                ),
                (
                    "Alpine Glow",
                    "Landscape",
                    "changes",
                    "Leave more space above the peak for copy.",
                ),
                ("Orbit Study", "Abstract", "pending", ""),
                (
                    "Blue Hour",
                    "Landscape",
                    "approved",
                    "Approved for the editorial spread.",
                ),
                ("Signal Field", "Abstract", "pending", ""),
            ]
            for day, (title, tag, status, note) in enumerate(samples, 1):
                slug = title.lower().replace(" ", "-")
                when = f"2026-01-{7-day:02}T12:00:00"
                history = [dict(status=status, note=note, at=when)] if note else []
                c.execute(
                    "INSERT INTO photos (id,title,description,tag,image_url,created_at,history) VALUES (?,?,?,?,?,?,?)",
                    (
                        "demo-" + slug,
                        title,
                        "Studio series  /  " + title,
                        tag,
                        f"/static/demo/{slug}.svg",
                        when,
                        json.dumps(history),
                    ),
                )

    @staticmethod
    def _decode(row):
        photo = dict(row)
        photo["history"] = json.loads(photo["history"])
        return photo

    def list(self):
        with self._conn() as c:
            return [
                self._decode(row)
                for row in c.execute("SELECT * FROM photos ORDER BY created_at DESC")
            ]

    def get(self, pid):
        with self._conn() as c:
            row = c.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
            return self._decode(row) if row else None

    def save_file(self, file_storage):
        ext = file_storage.filename.rsplit(".", 1)[-1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        path = os.path.join(self.upload_dir, secure_filename(fname))
        file_storage.save(path)
        return f"/static/uploads/{fname}", fname

    def delete_file(self, filename):
        if not filename:
            return
        path = os.path.join(self.upload_dir, secure_filename(filename))
        if os.path.exists(path):
            os.remove(path)

    def create(self, photo):
        with self._conn() as c:
            c.execute(
                "INSERT INTO photos (id,title,description,tag,image_url,filename,created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    photo["id"],
                    photo["title"],
                    photo["description"],
                    photo["tag"],
                    photo["image_url"],
                    photo["filename"],
                    photo["created_at"],
                ),
            )

    def update(self, photo):
        with self._conn() as c:
            result = c.execute(
                "UPDATE photos SET title=?,description=?,tag=?,history=?,image_url=?,filename=?,version=version+1 WHERE id=? AND version=?",
                (
                    photo["title"],
                    photo["description"],
                    photo["tag"],
                    json.dumps(photo["history"]),
                    photo["image_url"],
                    photo.get("filename"),
                    photo["id"],
                    photo["version"],
                ),
            )
            if not result.rowcount:
                raise Conflict()

    def delete(self, photo):
        with self._conn() as c:
            if not c.execute(
                "DELETE FROM photos WHERE id=? AND version=?",
                (photo["id"], photo["version"]),
            ).rowcount:
                raise Conflict()
        self.delete_file(photo.get("filename"))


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
        except ResourceExistsError:
            pass
        self.blob_container = self.blob_service.get_container_client(BLOB_CONTAINER)

    def list(self):
        items = list(self.container.read_all_items())
        items.sort(key=lambda x: x.get("created_at", ""), reverse=True)
        return items

    def get(self, pid):
        try:
            return self.container.read_item(item=pid, partition_key=pid)
        except CosmosResourceNotFoundError:
            return None

    def save_file(self, file_storage):
        ext = file_storage.filename.rsplit(".", 1)[-1].lower()
        fname = f"{uuid.uuid4().hex}.{ext}"
        blob = self.blob_container.get_blob_client(fname)
        blob.upload_blob(
            file_storage.stream.read(),
            overwrite=True,
            content_settings=ContentSettings(content_type=Image.MIME[FORMATS[ext]]),
        )
        return blob.url, fname

    def delete_file(self, filename):
        if not filename:
            return
        try:
            self.blob_container.delete_blob(filename)
        except Exception:
            pass

    def create(self, photo):
        self.container.create_item(photo)

    @contextmanager
    def _conditional(self, photo):
        try:
            yield dict(
                etag=photo["_etag"], match_condition=MatchConditions.IfNotModified
            )
        except CosmosHttpResponseError as error:
            if error.status_code in (404, 412):
                raise Conflict() from error
            raise

    def update(self, photo):
        photo["version"] = photo.get("version", 0) + 1
        with self._conditional(photo) as condition:
            self.container.replace_item(item=photo["id"], body=photo, **condition)

    def delete(self, photo):
        with self._conditional(photo) as condition:
            self.container.delete_item(
                item=photo["id"], partition_key=photo["id"], **condition
            )
        self.delete_file(photo.get("filename"))


store = AzureStore() if USE_AZURE else LocalStore()
print(
    f"[lumen] storage backend: {'Azure' if USE_AZURE else 'local SQLite + filesystem'}"
)


STATUSES = {
    "pending": "In review",
    "changes": "Changes requested",
    "approved": "Approved",
}


@app.context_processor
def workspace():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return dict(
        csrf=session["csrf"],
        statuses=STATUSES,
        backend="Azure" if USE_AZURE else "Local",
    )


@app.before_request
def protect_forms():
    if request.method == "POST" and (
        not session.get("csrf") or request.form.get("csrf") != session["csrf"]
    ):
        abort(400, "Session expired. Reload the page and try again.")


def status(photo):
    history = photo.get("history", [])
    return history[-1]["status"] if history else "pending"


def lookup(pid):
    photo = store.get(pid)
    if not photo:
        abort(404)
    photo.setdefault("history", [])
    photo.setdefault("version", 0)
    if request.method == "POST" and request.form.get("version") != str(
        photo["version"]
    ):
        raise Conflict()
    return photo


@app.route("/")
def index():
    photos = store.list()
    for photo in photos:
        photo["status"] = status(photo)
    counts = Counter(p["status"] for p in photos)
    tags = sorted({p["tag"] for p in photos}, key=str.casefold)
    q = request.args.get("q", "").strip()
    tag = request.args.get("tag", "")
    state = request.args.get("status", "")
    if state and state not in STATUSES:
        abort(400)
    results = [
        p
        for p in photos
        if (not state or state == p["status"])
        and (not tag or tag == p["tag"])
        and q.casefold()
        in " ".join(p.get(k) or "" for k in ("title", "tag", "description")).casefold()
    ]
    order = request.args.get("sort", "new")
    if order == "old":
        results.reverse()
    if order == "title":
        results.sort(key=lambda p: p["title"].casefold())
    return render_template(
        "index.html",
        photos=results,
        total=len(photos),
        counts=counts,
        tags=tags,
        q=q,
        tag=tag,
        state=state,
        order=order,
    )


@app.route("/photo/<pid>")
def detail(pid):
    photo = lookup(pid)
    return render_template("detail.html", photo=photo, state=status(photo))


@app.post("/photo/<pid>/review")
def review(pid):
    photo = lookup(pid)
    target = request.form.get("status")
    note = request.form.get("note", "").strip()
    if target not in STATUSES or target == status(photo) or len(note) > 500:
        abort(400)
    if target == "changes" and not note:
        flash("Describe the changes needed before submitting.", "error")
    else:
        photo["history"].append(
            dict(status=target, note=note, at=datetime.now(timezone.utc).isoformat())
        )
        store.update(photo)
        flash("Review saved.", "success")
    return redirect(url_for("detail", pid=pid))


def valid_image(file):
    ext = file.filename.rpartition(".")[2].lower()
    if "." not in file.filename or ext not in FORMATS:
        return False
    try:
        with Image.open(file.stream) as image:
            if image.format != FORMATS[ext] or image.width * image.height > 24000000:
                return False
            image.verify()
        file.stream.seek(0)
        with Image.open(file.stream) as image:
            image.load()
        return True
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False
    finally:
        file.stream.seek(0)


def metadata():
    fields = {
        key: request.form.get(key, "").strip()
        for key in ("title", "tag", "description")
    }
    fields["tag"] = fields["tag"] or "untagged"
    if (
        not fields["title"]
        or len(fields["title"]) > 100
        or len(fields["tag"]) > 40
        or len(fields["description"]) > 2000
    ):
        abort(400)
    return fields


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if request.method == "POST":
        fields = metadata()
        file = request.files.get("image")
        if not file or not valid_image(file):
            flash("Choose a valid JPG, PNG, GIF or WebP up to 24 megapixels.", "error")
            return render_template("upload.html"), 400
        url, fname = store.save_file(file)
        try:
            store.create(
                dict(
                    fields,
                    id=uuid.uuid4().hex,
                    image_url=url,
                    filename=fname,
                    created_at=datetime.now(timezone.utc).isoformat(),
                    history=[],
                    version=0,
                )
            )
        except Exception:
            store.delete_file(fname)
            raise
        flash("Asset added to the review queue.", "success")
        return redirect(url_for("index"))
    return render_template("upload.html")


@app.route("/photo/<pid>/edit", methods=["GET", "POST"])
def edit(pid):
    photo = lookup(pid)
    if request.method == "POST":
        photo.update(metadata())
        revision = request.files.get("image")
        if revision:
            if not valid_image(revision):
                flash(
                    "Choose a valid JPG, PNG, GIF or WebP up to 24 megapixels.", "error"
                )
                return render_template("edit.html", photo=photo), 400
            old = photo.get("filename")
            photo["image_url"], photo["filename"] = store.save_file(revision)
            photo["history"].append(
                dict(
                    status="pending",
                    note="New artwork uploaded.",
                    at=datetime.now(timezone.utc).isoformat(),
                )
            )
            try:
                store.update(photo)
            except Exception:
                store.delete_file(photo["filename"])
                raise
            store.delete_file(old)
        else:
            store.update(photo)
        flash("Asset updated.", "success")
        return redirect(url_for("detail", pid=pid))
    return render_template("edit.html", photo=photo)


@app.post("/photo/<pid>/delete")
def delete(pid):
    store.delete(lookup(pid))
    flash("Asset deleted.", "success")
    return redirect(url_for("index"))


@app.errorhandler(409)
@app.errorhandler(413)
@app.errorhandler(404)
def problem(error):
    message = {
        409: "This asset changed. Reopen it before submitting again.",
        413: "Upload exceeds the 16 MB request limit.",
        404: "Asset not found.",
    }
    return (
        render_template("404.html", code=error.code, message=message[error.code]),
        error.code,
    )


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", 5000)))
