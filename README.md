# Peachjar Flyer Gallery for ScreenCloud

Scrapes the school's Peachjar district page, downloads each currently posted
flyer PDF, renders the first page as a high-res image, and publishes a
self-rotating gallery page that ScreenCloud displays as a single web link.

**How it works:**
- GitHub Actions runs twice on weekdays
- Playwright opens the Peachjar page and pulls flyer PDF URLs
- Each PDF's first page is rendered to a JPG using PyMuPDF
- A single `docs/index.html` is generated that rotates through all flyer images
- GitHub Pages serves it at a stable URL
- ScreenCloud displays that one URL — flyers update automatically

## Setup

### 1. Create the repo

Drop all the files into a new GitHub repo, preserving the structure:

```
.
├── .github/workflows/update-flyers.yml
├── docs/                  (created on first run)
│   ├── index.html         (the rotating gallery)
│   ├── flyers.json        (manifest)
│   └── flyers/*.jpg       (rendered first pages)
├── scrape_flyers.py
├── requirements.txt
└── README.md
```

### 2. Enable GitHub Pages

**Settings → Pages**:
- Source: Deploy from a branch
- Branch: `main`, folder: `/docs`

After the first run, the gallery is live at:
```
https://<your-username>.github.io/<repo-name>/
```

### 3. Run it once manually

**Actions → Update Flyer Gallery → Run workflow**. This generates the page
right away. If it fails, check the **debug-output** artifact — it contains
the rendered Peachjar page and a screenshot.

### 4. Add to ScreenCloud

In ScreenCloud:
1. Add Content → **Link** (web page tile)
2. Paste your GitHub Pages URL
3. The page rotates flyers internally every 8 seconds and reloads itself every
   hour, so set ScreenCloud's tile duration to however long you want the
   flyer block to play before moving to the next content

## Tweaking

**Rotation speed:** `SLIDE_SECONDS` at the top of `scrape_flyers.py` (default 8).

**Schedule:** Cron in `update-flyers.yml`. Currently 7am & 3pm ET, weekdays.

**Image quality:** `RENDER_ZOOM` (default 2.0 = 2x DPI). Bigger = sharper but
larger files. 1080p TVs are fine with 2.0; 4K may benefit from 3.0.

**Different school / district:** Change `PEACHJAR_URL` at the top of
`scrape_flyers.py`.

## When it breaks

Peachjar's UI changes occasionally. If the scrape returns zero flyers:

1. Open the failed Actions run, download the **debug-output** artifact
2. Look at `last_screenshot.png` — does it show the flyers? If yes, the page
   loaded fine and we just need to fix the parser
3. Look at `last_page.html` and find what attribute or class the flyer cards
   are using now
4. Update the `anchor_data` selector in `scrape_flyer_links()` to match

## Running locally

```bash
pip install -r requirements.txt
python -m playwright install chromium
python scrape_flyers.py
open docs/index.html
```
