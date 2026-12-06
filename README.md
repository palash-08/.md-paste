# md.paste

A minimal, fast Markdown pastebin and sequential directory notebook styled with the **Rosé Pine** (Dark & Dawn) palette, cyan & teal accents, Geist typography, and subtle GSAP motion inspired by [palash.pro](https://palash.pro).

Built on **zero external Python dependencies** (Python 3.10+ stdlib + SQLite) so it runs natively anywhere — locally, in Docker, or directly as a **Pelican Panel** egg.

## Features

- **Instant Markdown Pastebin (`/`)**
  - Opens directly into a split-pane editor (`Edit` | `Split` | `Preview`).
  - Anonymous one-off pastes (`/p/<id>`) with optional expiry (`Never`, `1h`, `1d`, `7d`, `30d`) and a one-time delete token.
  - Raw Markdown endpoints (`/p/<id>/raw` and `/<username>/<path>/raw`).
- **User Namespaces & Sequential Directory Reading (`/<username>/...`)**
  - Open signup with `scrypt` password hashing, `HttpOnly` session cookies, and Bearer API tokens (`mdp_...`).
  - Nested directory paths like `/palash/notes/0021.md`, `/palash/notes/0022.md`.
  - **Natural-sorted sequential reading** (`0021.md` → `0022.md`, `2.md` → `10.md`) with **Prev / Next** navigation cards and `j` / `k` keyboard shortcuts.
  - Note visibility levels: `public` (listed in directory), `unlisted` (accessible via link only), and `private` (owner-only).
  - Multi-`.md` drag-and-drop & file picker batch uploads directly into any folder.
- **Full Markdown Rendering**
  - GitHub Flavored Markdown (tables, task lists, strikethrough) sanitized via `DOMPurify`.
  - Syntax-highlighted code blocks (`highlight.js`) with language badge and one-click `Copy`.
  - **KaTeX** inline (`$...$`) and display (`$$...$$`) math.
  - **Mermaid** diagrams themed automatically for Rosé Pine Dark and Rosé Pine Dawn.
  - Sticky collapsible **Table of Contents** sidebar with scroll-spy highlighting.
- **UI & Shortcuts**
  - Circular view-transition dark/light theme toggle (`t`).
  - Built-in keyboard shortcuts dialog (`?`).

---

## Quickstart (Local)

Requires **Python 3.10+** (no `pip install` needed):

```bash
git clone https://github.com/palash-08/.md-paste.git
cd .md-paste
python3 app.py
```

Open `http://localhost:8080`.

---

## Pelican Panel Deployment

This repository includes a ready-to-import Pelican Panel egg at [`pelican-egg.json`](pelican-egg.json).

1. In your **Pelican Panel** admin area, go to **Nests / Eggs → Import Egg**.
2. Upload `pelican-egg.json`.
3. Create a new server using the **md.paste** egg and select any Python yolk (`ghcr.io/pelican-eggs/yolks:python_3.12`, `3.11`, or `3.10`).
4. Assign a port allocation (`SERVER_PORT` is detected automatically by `app.py`).
5. Start the server — it clones the repo, initializes `/home/container/data/mdpaste.db`, and prints `Listening on http://...`.

---

## Docker

```bash
docker compose up -d --build
```

Data is persisted in the `/data` volume (`mdpaste.db` and auto-generated `.secret`).

---

## CLI Usage (Uploading `0021.md`, `0022.md`, ...)

Generate or copy your personal API token from `/settings` (`mdp_...`).

**Upload a single note:**

```bash
curl -X PUT \
  -H "Authorization: Bearer mdp_your_token_here" \
  -H "Content-Type: text/markdown" \
  -H "X-Note-Visibility: public" \
  --data-binary @0021.md \
  "http://localhost:8080/api/note/palash/notes/0021.md"
```

**Upload an entire folder of sequential `.md` files:**

```bash
for f in *.md; do
  curl -fsS -X PUT \
    -H "Authorization: Bearer mdp_your_token_here" \
    -H "Content-Type: text/markdown" \
    --data-binary @"$f" \
    "http://localhost:8080/api/note/palash/notes/$f" > /dev/null
  echo "Uploaded $f"
done
```

---

## Configuration (Environment Variables)

| Variable | Default | Description |
| --- | --- | --- |
| `SERVER_PORT` / `PORT` | `8080` | HTTP port (`SERVER_PORT` takes precedence for Pelican) |
| `HOST` | `0.0.0.0` | Bind address |
| `DATA_DIR` | `./data` | Directory for SQLite database and `.secret` |
| `DB_PATH` | `<DATA_DIR>/mdpaste.db` | Explicit SQLite database file path |
| `SITE_TITLE` | `md.paste` | Site title shown in browser tabs |
| `ALLOW_SIGNUPS` | `true` | Allow public account registration (`true` / `false`) |
| `MAX_PASTE_BYTES` | `524288` | Max size per paste/note in bytes (512 KB) |
| `SECRET_KEY` | *(auto-generated)* | HMAC key for hashing tokens (auto-persisted in `DATA_DIR/.secret`) |

---

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `n` | New paste / open editor |
| `t` | Toggle Rosé Pine Dark / Dawn theme |
| `j` / `→` | Next note in directory |
| `k` / `←` | Previous note in directory |
| `e` | Edit note (owner) or fork to editor |
| `r` | Open raw Markdown view |
| `d` | Download Markdown (`.md`) file |
| `/` | Focus filter input in directory view |
| `Ctrl` + `Enter` | Publish paste / save note from editor |
| `?` | Toggle keyboard shortcuts modal |

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```
