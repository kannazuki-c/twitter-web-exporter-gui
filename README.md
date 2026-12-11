<h4 align="right"><strong>English</strong> | <a href="README.zh-CN.md">简体中文</a></h4>
<p align="center">
    <img src=https://github.com/user-attachments/assets/ddde58c9-df14-4cbd-a344-f8357764c31e width=138/>
</p>
<h1 align="center">twegui</h1>
<p align="center"><strong>Turn the JSON you export with <a href="https://github.com/prinsss/twitter-web-exporter">twitter-web-exporter</a> into your own tweet and media library that you can browse any time.</strong></p>
<div align="center">
    <a href="https://github.com/kannazuki-c/twitter-web-exporter-gui/releases" target="_blank">
    <img src="https://img.shields.io/github/v/release/kannazuki-c/twitter-web-exporter-gui"></a>
    <a href="" target="_blank">
    <img src="https://img.shields.io/badge/license-GPLv3-c"></a>
    <a href="" target="_blank">
    <img src="https://img.shields.io/badge/python-3.12-a?logo=python&logoColor=white&labelColor=gray&color=blue"></a>
<p align="center">
    <img src=https://github.com/user-attachments/assets/dad59659-4410-407f-9315-b144e75d6245 width=500/>
</p>

</div>

## Introduction

twegui imports the JSON exported by twitter-web-exporter into a local SQLite database, downloads the photos and videos with aria2, and lets you browse everything over your local network through its built-in web server.

It has two parts:

- **Background service**: serves the web pages and runs downloads, thumbnails, integrity checks and backups. It does not need the desktop window and can be set to start at boot, so the library stays reachable even when nobody is signed in to Windows.
- **Desktop console**: imports JSON, manages the database and restore points, configures access control and backups, and starts or stops the service. After you close the window, a tray icon keeps showing the service status.

The interface is available in English and Chinese. Translations into other languages are welcome.

## ✨ Features

### 📦 Archive

- Duplicate tweets are skipped on import; retweets, quoted tweets and their media are recognized
- Deletion library: tweets moved there are skipped by later imports, so they are never added or downloaded again
- Restore points are created before the database changes, so you can go back to any earlier state
- Full-text search over tweet text, display names and usernames

### 📥 Media

- Bundled aria2 (1.37.0) finds the photos and videos that are not downloaded yet and fetches them in one go
- Files are stored by year and batch in `downloads/<year>.G<batch>/`, with photos and videos kept apart
- Failed downloads show the reason, so you can retry them
- Video thumbnails (requires ffmpeg)
- Integrity check that finds damaged or unplayable media files

### 🌐 Web browsing

Open it in a browser on any computer, phone or tablet on your local network.

- Timeline and gallery modes; the gallery lightbox shows full-size photos, plays videos and shows the tweet text
- Authors page: sort by tweet count, media count or most recently added, and tap an author to see their tweets
- Tags: tag tweets and filter by tag
- Dashboard: tweet and media counts, undownloaded media, disk usage, last backup and background tasks
- Export the current filter results, with their downloaded media, as a zip file
- Background task progress is pushed live, with no need to refresh

### 🔒 Access control

- IP whitelist
- Login accounts with two roles, administrator and read-only viewer; only password hashes are stored
- Viewers cannot see host paths and cannot start downloads, delete tweets or change anything else

### 💾 Backup

Sync the database, settings and media to another folder or a network share such as a NAS. When the service runs at boot, use `\\server\share` paths: mapped drive letters are not available to it.

## 🚀 Getting started

### Release build

Download the archive from [Releases](https://github.com/kannazuki-c/twitter-web-exporter-gui/releases), extract it and run `twegui.exe`. The database, settings, logs and downloaded media are all kept in the program folder.

### From source

Requires Python 3.12.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe src\main.py
```

Run the tests:

```powershell
.venv\Scripts\python.exe -m pytest
```

Build (runs the tests first and only builds with PyInstaller if they all pass):

```powershell
.venv\Scripts\python.exe scripts\build.py
```

After changing Tailwind class names in the templates or JS, run `scripts\build_css.py` to regenerate the stylesheet (requires Node.js).

## 🛠️ Tech stack

- **Backend**: Python, Flask, SQLite (FTS5 full-text index), aria2
- **Desktop**: PySide6, PyInstaller
- **Web frontend**: Alpine.js, Tailwind CSS, PhotoSwipe

## 📋 Platform

Developed and tested on Windows only. The background service, run-at-boot task and tray icon depend on Windows; Mac and Linux have not been tested.
