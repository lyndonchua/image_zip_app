# Pinterest-Style Image Downloader

This is a stronger desktop image downloader that works more like image extractor sites.

It opens a real Chromium browser, scrolls the page, extracts rendered image URLs, downloads selected images, removes duplicates, and creates a ZIP.

## Use

Use only for images you own, images you have permission to download, or images that the website allows you to save.

## Install on Windows

1. Extract this ZIP.
2. Double-click:

```
install_windows.bat
```

3. After install, double-click:

```
run_windows.bat
```

## How to use

1. Paste a page, profile, board, or pin URL.
2. Keep **Open visible browser / keep login session** ticked for Pinterest.
3. Click **Detect Images**.
4. Let the browser open and load.
5. If Pinterest asks you to log in, log in once. The app keeps a local browser profile.
6. Wait for scanning to finish.
7. Select images.
8. Click **Download Selected + ZIP**.

## Settings

- **Scroll passes**: higher number finds more images. Try 20–40 for long Pinterest profiles.
- **Wait ms**: increase to 1500–2500 if images load slowly.
- **Min W / Min H**: filters small icons and avatars.
- **Convert to JPG**: converts PNG/WebP/AVIF where possible.

## Build EXE

After install:

```
build_exe.bat
```

The EXE will be in:

```
dist\PinterestStyleImageDownloader.exe
```

## Why this is better than the earlier app

The earlier app only read page HTML. Pinterest loads most images after JavaScript runs and after scrolling. This version uses a real browser engine and extracts from the live rendered page.
