"""
Scrape Peachjar flyers, download each PDF, and render the first page as an image.

Output:
    docs/index.html       — auto-rotating gallery (point ScreenCloud here)
    docs/flyers/*.jpg     — first-page images
    docs/flyers.json      — manifest of current flyers
    debug/                — last-page HTML + screenshot for troubleshooting
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from zoneinfo import ZoneInfo

import fitz  # PyMuPDF — renders PDF pages to images
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------

PEACHJAR_URL = (
    "https://my.peachjar.com/jar"
    "?audienceId=35509&tab=school&districtId=35509&audienceType=district"
)

DISPLAY_TZ = ZoneInfo("America/New_York")

# How long each flyer is shown on the TV (seconds). Set in the rotating page.
SLIDE_SECONDS = 8

# Image rendering quality. 2.0 = 2x DPI of the source PDF (looks crisp on 1080p).
RENDER_ZOOM = 2.0

ROOT = Path(__file__).parent
DOCS_DIR = ROOT / "docs"
FLYERS_DIR = DOCS_DIR / "flyers"
DEBUG_DIR = ROOT / "debug"


# -----------------------------------------------------------------------------
# Data model
# -----------------------------------------------------------------------------

@dataclass
class Flyer:
    title: str
    pdf_url: str
    image_filename: str  # relative to docs/
    fetched_at: str


# -----------------------------------------------------------------------------
# Scrape Peachjar to find current flyer PDFs
# -----------------------------------------------------------------------------

def scrape_flyer_links() -> list[dict]:
    """Open Peachjar in a real browser and return a list of {title, pdf_url}."""
    DEBUG_DIR.mkdir(exist_ok=True)
    flyers: list[dict] = []
    seen_urls: set[str] = set()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1400, "height": 2000},
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        # Capture PDF URLs from network requests too — some sites lazy-load them.
        network_pdfs: list[str] = []

        def on_response(resp):
            url = resp.url
            ct = resp.headers.get("content-type", "")
            if "application/pdf" in ct or url.lower().endswith(".pdf"):
                if url not in network_pdfs:
                    network_pdfs.append(url)

        page.on("response", on_response)

        print(f"Loading {PEACHJAR_URL}", file=sys.stderr)
        page.goto(PEACHJAR_URL, wait_until="networkidle", timeout=60_000)

        # Peachjar lazy-loads flyer cards as you scroll — scroll to the bottom
        # a few times to make sure we see them all.
        try:
            for _ in range(8):
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(1500)
        except PlaywrightTimeout:
            pass

        html = page.content()
        (DEBUG_DIR / "last_page.html").write_text(html, encoding="utf-8")
        page.screenshot(path=str(DEBUG_DIR / "last_screenshot.png"), full_page=True)

        # Strategy A: pull <a> tags pointing at PDFs and use their visible text
        # (or surrounding card title) as the flyer title.
        anchor_data = page.evaluate(
            r"""
            () => {
              const out = [];
              const anchors = document.querySelectorAll('a[href]');
              for (const a of anchors) {
                const href = a.href || '';
                if (!href) continue;
                const looksLikePdf =
                  href.toLowerCase().includes('.pdf') ||
                  href.includes('/flyer/') ||
                  href.includes('peachjar-flyers');
                if (!looksLikePdf) continue;
                // Walk up to find a sensible title — card heading, alt text, or link text.
                let card = a.closest('[class*="card"], [class*="Card"], article, li, div');
                let title = '';
                if (card) {
                  const h = card.querySelector('h1,h2,h3,h4,h5,h6,[class*="title"],[class*="Title"]');
                  if (h && h.textContent) title = h.textContent.trim();
                  if (!title) {
                    const img = card.querySelector('img[alt]');
                    if (img && img.alt) title = img.alt.trim();
                  }
                }
                if (!title) title = (a.textContent || '').trim();
                if (!title) title = 'Untitled flyer';
                out.push({ title, href });
              }
              return out;
            }
            """
        )

        for entry in anchor_data:
            url = entry["href"]
            if url in seen_urls:
                continue
            seen_urls.add(url)
            flyers.append({"title": entry["title"][:200], "pdf_url": url})

        # Strategy B: anything we caught from the network that wasn't already linked
        for url in network_pdfs:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            flyers.append({"title": "Flyer", "pdf_url": url})

        browser.close()

    print(f"Found {len(flyers)} flyer candidates", file=sys.stderr)
    return flyers


# -----------------------------------------------------------------------------
# Download + render
# -----------------------------------------------------------------------------

def download_pdf(url: str, dest: Path) -> bool:
    """Download a PDF using Playwright (Peachjar may require browser context)."""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            response = context.request.get(url, timeout=60_000)
            if not response.ok:
                print(f"  HTTP {response.status} for {url}", file=sys.stderr)
                browser.close()
                return False
            ct = response.headers.get("content-type", "")
            body = response.body()
            browser.close()
            # Must look like a PDF (starts with %PDF-)
            if not body.startswith(b"%PDF"):
                print(f"  Not a PDF (content-type={ct}): {url}", file=sys.stderr)
                return False
            dest.write_bytes(body)
            return True
    except Exception as e:
        print(f"  Download error: {e}", file=sys.stderr)
        return False


def render_first_page(pdf_path: Path, image_path: Path) -> bool:
    """Render page 1 of the PDF as a JPEG."""
    try:
        doc = fitz.open(pdf_path)
        if doc.page_count == 0:
            doc.close()
            return False
        page = doc.load_page(0)
        matrix = fitz.Matrix(RENDER_ZOOM, RENDER_ZOOM)
        pix = page.get_pixmap(matrix=matrix, alpha=False)
        pix.save(image_path, jpg_quality=85)
        doc.close()
        return True
    except Exception as e:
        print(f"  Render error: {e}", file=sys.stderr)
        return False


def slug(text: str) -> str:
    """Make a filesystem-safe slug from a flyer title."""
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return s[:60] or "flyer"


def url_hash(url: str) -> str:
    """Short stable hash so we can detect duplicates and produce stable filenames."""
    return hashlib.sha1(url.encode()).hexdigest()[:8]


# -----------------------------------------------------------------------------
# Build the rotating gallery page
# -----------------------------------------------------------------------------

GALLERY_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>School Flyers</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    height: 100%; width: 100%;
    background: #000; overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}
  .stage {{ position: relative; width: 100vw; height: 100vh; }}
  .slide {{
    position: absolute; inset: 0;
    display: flex; align-items: center; justify-content: center;
    opacity: 0;
    transition: opacity 0.6s ease-in-out;
  }}
  .slide.active {{ opacity: 1; }}
  .slide img {{
    max-width: 100%; max-height: 100%;
    object-fit: contain;
    box-shadow: 0 0 60px rgba(0,0,0,0.4);
  }}
  .empty {{
    position: absolute; inset: 0;
    display: flex; align-items: center; justify-content: center;
    color: #888; font-size: 2vw;
  }}
  .footer {{
    position: absolute; bottom: 1.5vh; right: 2vw;
    color: rgba(255,255,255,0.35);
    font-size: 0.9vw;
  }}
</style>
</head>
<body>
<div class="stage" id="stage">
{slides_html}
{empty_html}
</div>
<div class="footer">{count} flyer{plural} &middot; Updated {updated_at}</div>
<script>
  (function() {{
    const slides = document.querySelectorAll('.slide');
    if (slides.length <= 1) return;
    let i = 0;
    slides[0].classList.add('active');
    setInterval(() => {{
      slides[i].classList.remove('active');
      i = (i + 1) % slides.length;
      slides[i].classList.add('active');
    }}, {slide_ms});

    // Re-fetch this page once an hour so new flyers show up automatically.
    setTimeout(() => location.reload(), 60 * 60 * 1000);
  }})();
</script>
</body>
</html>
"""


def build_gallery(flyers: list[Flyer], now: datetime) -> str:
    if not flyers:
        return GALLERY_TEMPLATE.format(
            slides_html="",
            empty_html='<div class="empty">No flyers posted right now.</div>',
            count=0,
            plural="s",
            updated_at=now.strftime("%b %-d, %-I:%M %p %Z"),
            slide_ms=SLIDE_SECONDS * 1000,
        )

    slides_html = "\n".join(
        f'<div class="slide"><img src="{escape(f.image_filename)}" alt="{escape(f.title)}"></div>'
        for f in flyers
    )
    return GALLERY_TEMPLATE.format(
        slides_html=slides_html,
        empty_html="",
        count=len(flyers),
        plural="" if len(flyers) == 1 else "s",
        updated_at=now.strftime("%b %-d, %-I:%M %p %Z"),
        slide_ms=SLIDE_SECONDS * 1000,
    )


def escape(s: str) -> str:
    return (s.replace("&", "&amp;").replace("<", "&lt;")
             .replace(">", "&gt;").replace('"', "&quot;"))


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------

def main() -> int:
    now = datetime.now(DISPLAY_TZ)
    DOCS_DIR.mkdir(exist_ok=True)
    FLYERS_DIR.mkdir(exist_ok=True)

    candidates = scrape_flyer_links()
    if not candidates:
        print("No flyer links found — see debug/last_page.html", file=sys.stderr)

    # Clear out old images so we don't accumulate stale flyers forever.
    for old in FLYERS_DIR.glob("*.jpg"):
        old.unlink()

    flyers: list[Flyer] = []
    tmp_pdf = ROOT / "tmp.pdf"

    for cand in candidates:
        title = cand["title"]
        pdf_url = cand["pdf_url"]
        h = url_hash(pdf_url)
        image_filename = f"flyers/{slug(title)}-{h}.jpg"
        image_path = DOCS_DIR / image_filename

        print(f"Processing: {title} ({pdf_url})", file=sys.stderr)
        if not download_pdf(pdf_url, tmp_pdf):
            continue
        if not render_first_page(tmp_pdf, image_path):
            continue

        flyers.append(Flyer(
            title=title,
            pdf_url=pdf_url,
            image_filename=image_filename,
            fetched_at=now.isoformat(),
        ))

    if tmp_pdf.exists():
        tmp_pdf.unlink()

    print(f"Successfully rendered {len(flyers)} flyer(s)", file=sys.stderr)

    # Write manifest JSON (useful for debugging / future RSS feed).
    (DOCS_DIR / "flyers.json").write_text(
        json.dumps([asdict(f) for f in flyers], indent=2),
        encoding="utf-8",
    )

    # Write rotating gallery page.
    (DOCS_DIR / "index.html").write_text(build_gallery(flyers, now), encoding="utf-8")
    print(f"Wrote {DOCS_DIR / 'index.html'}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
