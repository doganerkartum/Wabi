# LUMEN - Flask Photo Gallery

A dark, glassmorphism-styled photo gallery built with **Flask**, designed to run on **Azure App Service** with **Cosmos DB** for metadata and **Azure Blob Storage** for images, while also running locally with **SQLite** and the local filesystem.

> **Heads up:** This project is Azure-ready but not currently live. Azure costs money to keep running, and this app does not need to be online 24/7. The repo is set up so you can run it locally without any cloud credentials.

## What Is This?

LUMEN is a photo gallery where you can upload, browse, edit, and delete photos. It was built as an Azure portfolio project, with a dark neon glassmorphism-style UI and a responsive layout.

The demo images bundled with the project are placeholder artwork so fresh local runs are not empty, and that seed behavior can be turned off when you want to start with a blank gallery.

## Tech Stack

- **Python / Flask** - backend and routing
- **Azure App Service** - hosting when deployed
- **Azure Cosmos DB** - stores photo metadata such as title, tag, and description
- **Azure Blob Storage** - stores the actual image files
- **SQLite + local filesystem** - automatic fallback when Azure is not configured, so local development works with no extra setup

## Run Locally

No Azure account is needed for local development. If Azure environment variables are not set, the app automatically falls back to SQLite and a local uploads folder.

```bash
# 1. Clone the repo and set up a virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Start the app
python app.py
```

Then open [http://localhost:5000](http://localhost:5000).

On a fresh local run, the app seeds a few bundled demo images so the gallery is not empty for new clones.

If you want a blank local gallery instead, set `SEED_DEMO_PHOTOS=false` before starting the app.

## Deploy to Azure

If you want to host this on Azure:

1. Create an **App Service (Python 3.11)**, a **Cosmos DB (Core / NoSQL)** account, and a **Storage Account**.
2. In App Service -> **Configuration** -> **Application settings**, add these environment variables:

   | Key | Purpose |
   |-----|---------|
   | `COSMOS_URI` | Cosmos DB endpoint |
   | `COSMOS_KEY` | Cosmos DB primary key |
   | `COSMOS_DB` | Database name, default `lumen` |
   | `COSMOS_CONTAINER` | Container name, default `photos` |
   | `AZURE_STORAGE_CONNECTION_STRING` | Blob Storage connection string |
   | `BLOB_CONTAINER` | Blob container name, default `photos` |
   | `FLASK_SECRET` | Secret string for Flask sessions |

3. Set the startup command:

   ```
   gunicorn --bind=0.0.0.0 --timeout 600 app:app
   ```

4. Deploy via `az webapp up`, GitHub Actions, or the VS Code Azure extension.

## Features

- Upload photos with a title, tag, and description
- Browse a gallery grid with hover overlays
- Open a detail page for each photo
- Edit title, tag, and description after upload
- Delete photos
- Automatically switch between Azure storage and local storage depending on environment variables
- Responsive UI with flash messages and a custom 404 page
- Optional seeded demo images for first-run local previews

## Project Structure

```text
app.py                  # Main Flask app and storage layer (Azure / local)
requirements.txt
templates/
  base.html             # Shared layout
  index.html            # Gallery homepage
  detail.html           # Single photo page
  upload.html           # Upload form
  edit.html             # Edit form
  404.html              # Error page
static/
  css/style.css         # Glassmorphism and neon design system
  demo/                 # Bundled demo images for fresh local runs
  js/app.js             # Client-side interactions
  uploads/              # Local fallback for uploaded files
```

## Contributing

Pull requests are welcome. If you find a bug or have an idea for an improvement, open an issue or submit a PR.

## License

MIT - Feel free to play
