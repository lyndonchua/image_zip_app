import os
import re
import io
import time
import json
import queue
import hashlib
import zipfile
import threading
import urllib.parse
from dataclasses import dataclass
from typing import List, Dict, Tuple, Optional

import requests
from PIL import Image

import tkinter as tk
from tkinter import ttk, filedialog, messagebox


APP_TITLE = "Pinterest-Style Image Downloader"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif")


@dataclass
class ImageItem:
    url: str
    width: int = 0
    height: int = 0
    selected: bool = True
    source: str = "page"


def normalize_url(url: str) -> str:
    if not url:
        return ""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    url = url.split("#")[0]
    return url


def is_http_url(url: str) -> bool:
    return url.startswith("http://") or url.startswith("https://")


def clean_img_url(url: str) -> str:
    """
    Try to upgrade common thumbnail URLs to larger versions where possible.
    Does not invent URLs for every site; only conservative replacements.
    """
    url = normalize_url(url)

    # Pinterest common size paths:
    # .../236x/... or /474x/ or /564x/ can often be replaced with /originals/
    # If not available, the app falls back to the original thumbnail URL.
    if "pinimg.com" in url:
        url = re.sub(r"/\d+x/", "/originals/", url)
        url = url.replace("/236x/", "/originals/").replace("/474x/", "/originals/").replace("/564x/", "/originals/")
    return url


def guess_extension(content_type: str, url: str) -> str:
    ct = (content_type or "").lower()
    if "jpeg" in ct or "jpg" in ct:
        return ".jpg"
    if "png" in ct:
        return ".png"
    if "webp" in ct:
        return ".webp"
    if "gif" in ct:
        return ".gif"
    if "bmp" in ct:
        return ".bmp"
    if "avif" in ct:
        return ".avif"

    path = urllib.parse.urlparse(url).path.lower()
    for ext in IMAGE_EXTS:
        if path.endswith(ext):
            return ext
    return ".jpg"


def download_bytes(url: str, timeout: int = 40) -> Tuple[bytes, str]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
        "Referer": "https://www.pinterest.com/",
    }
    r = requests.get(url, headers=headers, timeout=timeout)
    r.raise_for_status()
    ct = r.headers.get("Content-Type", "")
    if "text/html" in ct.lower():
        raise RuntimeError("HTML returned instead of image")
    return r.content, ct


def maybe_convert_to_jpg(data: bytes, ext: str) -> Tuple[bytes, str]:
    if ext.lower() not in [".webp", ".png", ".avif"]:
        return data, ext
    try:
        img = Image.open(io.BytesIO(data)).convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=92)
        return out.getvalue(), ".jpg"
    except Exception:
        return data, ext


def image_dimensions(data: bytes) -> Tuple[int, int]:
    try:
        im = Image.open(io.BytesIO(data))
        return im.size
    except Exception:
        return 0, 0


def extract_images_with_playwright(url: str, scrolls: int, wait_ms: int, use_login_profile: bool, log_func) -> List[ImageItem]:
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        raise RuntimeError(
            "Playwright is not installed. Run install_windows.bat first."
        ) from e

    items: Dict[str, ImageItem] = {}

    js_extract = r"""
    () => {
      const urls = [];
      const add = (u, w=0, h=0, source='') => {
        if (!u) return;
        if (u.startsWith('data:')) return;
        urls.push({url: u, width: w || 0, height: h || 0, source});
      };

      document.querySelectorAll('img').forEach(img => {
        add(img.currentSrc || img.src, img.naturalWidth, img.naturalHeight, 'img');
        ['src','data-src','data-original','data-lazy-src','data-pin-media'].forEach(a => add(img.getAttribute(a), img.naturalWidth, img.naturalHeight, 'img-' + a));
        const ss = img.getAttribute('srcset');
        if (ss) {
          ss.split(',').forEach(part => {
            const u = part.trim().split(/\s+/)[0];
            add(u, img.naturalWidth, img.naturalHeight, 'srcset');
          });
        }
      });

      document.querySelectorAll('source').forEach(s => {
        const ss = s.getAttribute('srcset');
        if (ss) {
          ss.split(',').forEach(part => add(part.trim().split(/\s+/)[0], 0, 0, 'source-srcset'));
        }
      });

      document.querySelectorAll('meta[property="og:image"], meta[name="twitter:image"], meta[property="og:image:url"], meta[name="twitter:image:src"]').forEach(m => {
        add(m.getAttribute('content'), 0, 0, 'meta');
      });

      document.querySelectorAll('[style]').forEach(el => {
        const st = el.getAttribute('style') || '';
        [...st.matchAll(/url\(['"]?([^'")]+)['"]?\)/g)].forEach(m => add(m[1], 0, 0, 'background'));
      });

      // Also scan JSON/script text for image-ish URLs.
      document.querySelectorAll('script').forEach(s => {
        const text = s.textContent || '';
        const matches = text.match(/https?:\\\/\\\/[^"'\\]+?\.(?:jpg|jpeg|png|webp|gif|avif)(?:\?[^"'\\]*)?/gi) || [];
        matches.forEach(raw => {
          let u = raw.replaceAll('\\/', '/').replace(/\\u002F/g, '/');
          add(u, 0, 0, 'script-json');
        });
      });

      return urls;
    }
    """

    with sync_playwright() as p:
        profile_dir = os.path.abspath("browser_profile")
        if use_login_profile:
            browser = p.chromium.launch_persistent_context(
                profile_dir,
                headless=False,
                user_agent=USER_AGENT,
                viewport={"width": 1400, "height": 1000},
            )
            page = browser.pages[0] if browser.pages else browser.new_page()
        else:
            browser2 = p.chromium.launch(headless=True)
            browser = browser2.new_context(user_agent=USER_AGENT, viewport={"width": 1400, "height": 1000})
            page = browser.new_page()

        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(3000)

        for i in range(scrolls + 1):
            log_func(f"Scanning page... pass {i+1}/{scrolls+1}")
            try:
                rows = page.evaluate(js_extract)
                for r in rows:
                    raw = r.get("url", "")
                    if not raw:
                        continue
                    full = urllib.parse.urljoin(url, raw)
                    full = clean_img_url(full)
                    if not is_http_url(full):
                        continue
                    if full not in items:
                        items[full] = ImageItem(
                            url=full,
                            width=int(r.get("width") or 0),
                            height=int(r.get("height") or 0),
                            source=r.get("source") or "page"
                        )
            except Exception:
                pass

            page.mouse.wheel(0, 1400)
            page.wait_for_timeout(wait_ms)

        browser.close()

    return list(items.values())


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("1120x720")

        self.items: List[ImageItem] = []
        self.output_dir = os.path.abspath("downloads")

        self.scrolls = tk.IntVar(value=12)
        self.wait_ms = tk.IntVar(value=900)
        self.min_w = tk.IntVar(value=200)
        self.min_h = tk.IntVar(value=200)
        self.convert_jpg = tk.BooleanVar(value=False)
        self.login_profile = tk.BooleanVar(value=True)

        self._build()

    def _build(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")

        ttk.Label(top, text="Page / board / profile URL:").grid(row=0, column=0, sticky="w")
        self.url_entry = ttk.Entry(top)
        self.url_entry.grid(row=0, column=1, sticky="ew", padx=8)
        top.columnconfigure(1, weight=1)

        ttk.Button(top, text="1. Detect Images", command=self.detect).grid(row=0, column=2, padx=4)
        ttk.Button(top, text="Output Folder", command=self.choose_folder).grid(row=0, column=3, padx=4)

        opts = ttk.Frame(self, padding=(10, 0, 10, 8))
        opts.pack(fill="x")

        ttk.Label(opts, text="Scroll passes:").pack(side="left")
        ttk.Entry(opts, width=5, textvariable=self.scrolls).pack(side="left", padx=(2, 10))

        ttk.Label(opts, text="Wait ms:").pack(side="left")
        ttk.Entry(opts, width=6, textvariable=self.wait_ms).pack(side="left", padx=(2, 10))

        ttk.Label(opts, text="Min W:").pack(side="left")
        ttk.Entry(opts, width=6, textvariable=self.min_w).pack(side="left", padx=(2, 10))

        ttk.Label(opts, text="Min H:").pack(side="left")
        ttk.Entry(opts, width=6, textvariable=self.min_h).pack(side="left", padx=(2, 10))

        ttk.Checkbutton(opts, text="Open visible browser / keep login session", variable=self.login_profile).pack(side="left", padx=(8, 12))
        ttk.Checkbutton(opts, text="Convert to JPG", variable=self.convert_jpg).pack(side="left")

        mid = ttk.Frame(self, padding=10)
        mid.pack(fill="both", expand=True)

        cols = ("sel", "size", "url", "source")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("sel", text="Use")
        self.tree.heading("size", text="Detected Size")
        self.tree.heading("url", text="Image URL")
        self.tree.heading("source", text="Source")

        self.tree.column("sel", width=55, anchor="center")
        self.tree.column("size", width=120, anchor="center")
        self.tree.column("url", width=760)
        self.tree.column("source", width=120, anchor="center")

        scroll = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self.toggle)

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Select All", command=lambda: self.set_all(True)).pack(side="left")
        ttk.Button(bottom, text="Select None", command=lambda: self.set_all(False)).pack(side="left", padx=4)
        ttk.Button(bottom, text="2. Download Selected + ZIP", command=self.download_zip).pack(side="left", padx=16)

        self.status = tk.StringVar(value="Paste URL, then Detect Images. For Pinterest, keep visible browser enabled.")
        ttk.Label(bottom, textvariable=self.status).pack(side="left", padx=10)

        note = ttk.Label(
            self,
            text="Use only for images you own, have permission to download, or are otherwise allowed to save. Some sites still block automation.",
            padding=(10, 0, 10, 8),
            foreground="#555"
        )
        note.pack(fill="x")

    def log(self, text):
        self.status.set(text)
        self.update_idletasks()

    def choose_folder(self):
        folder = filedialog.askdirectory()
        if folder:
            self.output_dir = folder
            self.log("Output folder: " + folder)

    def refresh(self):
        for r in self.tree.get_children():
            self.tree.delete(r)
        for i, it in enumerate(self.items):
            size = f"{it.width}×{it.height}" if it.width and it.height else "unknown"
            self.tree.insert("", "end", iid=str(i), values=("✓" if it.selected else "", size, it.url, it.source))
        self.log(f"Detected {len(self.items)} image URLs.")

    def set_all(self, val):
        for it in self.items:
            it.selected = val
        self.refresh()

    def toggle(self, event=None):
        for iid in self.tree.selection():
            self.items[int(iid)].selected = not self.items[int(iid)].selected
        self.refresh()

    def detect(self):
        url = self.url_entry.get().strip()
        if not url:
            messagebox.showerror("Missing URL", "Paste a URL first.")
            return

        def worker():
            try:
                self.log("Opening browser and scanning images...")
                items = extract_images_with_playwright(
                    url=url,
                    scrolls=max(0, int(self.scrolls.get())),
                    wait_ms=max(200, int(self.wait_ms.get())),
                    use_login_profile=bool(self.login_profile.get()),
                    log_func=self.log
                )

                mw = max(0, int(self.min_w.get() or 0))
                mh = max(0, int(self.min_h.get() or 0))

                filtered = []
                seen = set()
                for it in items:
                    if it.url in seen:
                        continue
                    seen.add(it.url)
                    # Keep unknown-size images because dimensions may only be known after download.
                    if it.width and it.height:
                        if it.width < mw or it.height < mh:
                            continue
                    filtered.append(it)

                self.items = filtered
                self.refresh()
            except Exception as e:
                self.log("Detection failed.")
                messagebox.showerror("Detection failed", str(e))

        threading.Thread(target=worker, daemon=True).start()

    def download_zip(self):
        selected = [it for it in self.items if it.selected]
        if not selected:
            messagebox.showerror("No images selected", "Select at least one image.")
            return

        def worker():
            stamp = time.strftime("%Y%m%d_%H%M%S")
            folder = os.path.join(self.output_dir, f"images_{stamp}")
            os.makedirs(folder, exist_ok=True)

            mw = max(0, int(self.min_w.get() or 0))
            mh = max(0, int(self.min_h.get() or 0))

            saved = []
            seen_hashes = set()
            failures = 0

            for idx, it in enumerate(selected, 1):
                try:
                    self.log(f"Downloading {idx}/{len(selected)}...")
                    url_try = it.url
                    try_urls = [url_try]

                    # If upgraded Pinterest original fails, fall back to common thumbnail versions.
                    if "pinimg.com/originals/" in url_try:
                        try_urls += [
                            url_try.replace("/originals/", "/736x/"),
                            url_try.replace("/originals/", "/564x/"),
                            url_try.replace("/originals/", "/474x/"),
                            url_try.replace("/originals/", "/236x/")
                        ]

                    data = None
                    ct = ""
                    for u in try_urls:
                        try:
                            data, ct = download_bytes(u)
                            break
                        except Exception:
                            continue
                    if data is None:
                        raise RuntimeError("failed all URL variants")

                    w, h = image_dimensions(data)
                    if (mw and w and w < mw) or (mh and h and h < mh):
                        continue

                    digest = hashlib.sha256(data).hexdigest()
                    if digest in seen_hashes:
                        continue
                    seen_hashes.add(digest)

                    ext = guess_extension(ct, it.url)
                    if self.convert_jpg.get():
                        data, ext = maybe_convert_to_jpg(data, ext)

                    filename = f"{len(saved)+1:03d}{ext}"
                    path = os.path.join(folder, filename)
                    with open(path, "wb") as f:
                        f.write(data)
                    saved.append(path)
                except Exception:
                    failures += 1

            if not saved:
                self.log("No images downloaded.")
                messagebox.showwarning("No images downloaded", "The site may be blocking automated downloads, or the detected URLs were thumbnails/protected.")
                return

            zip_path = os.path.join(self.output_dir, f"images_{stamp}.zip")
            with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
                for p in saved:
                    z.write(p, os.path.basename(p))

            self.log(f"Done. Saved {len(saved)} images. ZIP: {zip_path}")
            messagebox.showinfo("Done", f"Saved {len(saved)} images.\nFailed/skipped: {failures}\nZIP:\n{zip_path}")

        threading.Thread(target=worker, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
