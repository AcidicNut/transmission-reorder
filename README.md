# Transmission Prioritizer

A Python script that dynamically manages **torrent prioritization** and **queue limits** in Transmission.

It adjusts torrent queue positions based on configurable weighted metrics (speed, peers, ETA, etc.), enforces global download limits, prevents unnecessary seeding, and ensures Transmission session limits are kept in sync with your `.env` configuration.

---

## 🚀 Features
- ✅ **Dynamic prioritization** of torrents based on weighted scores
- ✅ **Queue reordering** (incomplete torrents first, completed last)
- ✅ **Global download limit** (`DOWNLOAD_LIMIT_GLOBAL`)
- ✅ **Metadata prioritization** with a separate limit (`METADATA_RETRIEVAL_LIMIT`)
- ✅ **Seeding control** (stop completed torrents, configurable seed ratio & idle limits)
- ✅ **Logging** to console and optional rotating log file
- ✅ **Configurable via `.env` file** (no hardcoded values)

---

## 📦 Installation

Clone this repository and install dependencies:

* `transmission-rpc`
* `python-dotenv`

---

## ⚙️ Configuration

Create a `.env` file in the project root. There is a sample `.env.example` file provided.

---

## 🧮 Torrent Priority Scoring

Each torrent gets a **priority score** based on normalized values of:

* `download_speed`
* `completion`
* `num_peers`
* `num_trackers`
* `num_seeds`
* `eta_seconds` (inverse normalized, lower is better)
* `activity_timestamp`

Weights are configurable in `.env`. Higher weights = stronger influence on score.
Torrents are reordered so **incomplete torrents come first** (by score), followed by completed torrents.

---

## ▶️ Usage

Run the script manually:

```bash
python reorder.py
```

It will:

1. Connect to Transmission
2. Adjust session limits
3. Reorder torrents
4. Start/stop torrents according to global limits

---

## 📝 Logging

* Logs are written to **stdout** (console).
* If `LOG_FILE_PATH` is set and writable, logs are also written to a **rotating file** (rotates daily, keeps 7 backups).

Example log snippet:

```
2025-09-13 16:20:12 - INFO - --- Starting one-time priority adjustment ---
2025-09-13 16:20:12 - INFO - Download queue enabled and size set to 20.
2025-09-13 16:20:12 - INFO - Score for 'Ubuntu ISO': 85.30 (Speed: 5MB/s, Comp: 0.55, Peers: 20, ETA: 300.00)
2025-09-13 16:20:12 - INFO - Started torrent 'Ubuntu ISO' for downloading.
2025-09-13 16:20:12 - INFO - --- One-time adjustment complete. ---
```

---

## 🔄 Automation

You can run this script periodically using **cron** or **systemd timers** for continuous torrent management. Example cronjob (every 5 minutes):

```cron
*/5 * * * * /usr/bin/python3 /path/to/reorder.py >> /var/log/reorder.log 2>&1
```

---
