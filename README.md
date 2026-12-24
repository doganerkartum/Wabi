# Wabi

[![Workspace tests](https://github.com/doganerkartum/Wabi/actions/workflows/tests.yml/badge.svg)](https://github.com/doganerkartum/Wabi/actions/workflows/tests.yml)

Ever opened a folder full of files called `final.png`, `final_v2.png` and `final_for_real.png` and wondered which one actually got approved?

Wabi is a little review studio for artwork. Drop in a draft, leave a note and see what's ready to go. When the artwork changes, the feedback sticks around and the new draft gets a fresh review.

![Wabi library showing six pieces of artwork and their review status](docs/library.png)

## Take it for a spin

You'll need Python 3.12. The local demo comes with six illustrations, so you can jump straight in without an Azure account.

```sh
git clone https://github.com/doganerkartum/Wabi.git
cd Wabi
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS and Linux. Then run

```sh
python -m pip install -r requirements.txt
python app.py
```

Open [localhost:5000](http://localhost:5000) and pick **Solar Echo**.

## A quick lap around the studio

1. **Leave a note.** Try “Could we get a little more contrast between the hills?” and hit **Request changes**.
2. **Bring in a revision.** Open **Changes requested**, pick the same piece and choose **Edit**. Attach a new image and save. The piece moves back to **In review**.
3. **Give it the green light.** Click **Approve** and head back to the library. The progress bar updates, and you can still read the earlier feedback.

![Solar Echo with a change request and review history](docs/review.png)

One heads-up before you try this with your own work. Replacing an upload removes the previous file. Wabi keeps the notes and decisions, so keep your original artwork somewhere safe.

<details>
<summary>Curious how it looks on a phone?</summary>

<img src="docs/mobile.png" width="320" alt="Wabi on mobile with two rows of review filters and a single column of artwork">

</details>

## A few things worth poking at

- **Open the same draft in two tabs.** Approve it in one, then try changing it in the other. The second tab gets an HTTP 409 so it can't quietly undo the first decision.
- **Bookmark a filtered view.** Search across titles, descriptions and collections. The filters and sort order live in the URL, so you can come back to the same queue.
- **Try a blank library.** Set `SEED_DEMO_PHOTOS=false` before the first run to skip the sample artwork.

## Under the hood

Flask and Jinja render the pages. A small bit of JavaScript handles filters, file selection and feedback prompts. The lettering is Permanent Marker and Nunito, both [served locally](static/fonts).

| | Local setup | Azure setup |
| --- | --- | --- |
| Artwork | `static/uploads/` | Blob Storage |
| Metadata and review history | SQLite | Cosmos DB |
| Conflicting edits | Conditional updates with a version number | Conditional writes with an ETag |

Pillow checks the image format against the file extension and decodes the first frame. Uploads accept JPG, PNG, GIF and WebP, with a 24 MP image limit and a 16 MiB request limit. Forms use session-bound CSRF tokens.

### Running the tests

```sh
python -m unittest -v
```

The [test suite](test_app.py) uses temporary databases and mocks Cosmos DB writes. GitHub Actions runs it on pushes and pull requests. Live Azure integration needs a separate check.

<details>
<summary>Setting up Azure or bringing an older gallery along?</summary>

Wabi reads process environment variables directly. Use [.env.example](.env.example) as a reference. Set `COSMOS_URI`, `COSMOS_KEY` and `AZURE_STORAGE_CONNECTION_STRING` together to switch to Azure. Set a strong, stable `FLASK_SECRET` across workers and check the startup log for the active storage backend.

The original database names are intentional. Existing galleries still use `lumen.db` locally and `lumen` as the default Cosmos database. Back up your data before the first run. Wabi adds review history and version columns to existing SQLite galleries on startup.

The default Cosmos container is `photos` with partition key `/id`. The blob container also defaults to `photos`. Override these with `COSMOS_DB`, `COSMOS_CONTAINER` and `BLOB_CONTAINER`.

For Linux App Service, use `gunicorn --bind=0.0.0.0:8000 app:app`.

</details>

**Before sharing a workspace publicly**, add sign-in, permissions and private file delivery. Right now anyone who can reach the app can edit or delete artwork, and the Azure adapter expects publicly readable blobs. Stick to demo artwork for now. Large libraries will also need database-side filtering and pagination.
