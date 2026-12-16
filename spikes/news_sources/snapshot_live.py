"""Take one snapshot of the live feeds, to size Session 2's polling interval.

Network: one GET per feed below, 3 s apart. Nothing else.
  - ET Markets > Stocks RSS
  - NSE corporate announcements RSS (never any nseindia.com/api/ endpoint)
  - Business Standard Markets RSS (Moneycontrol's replacement; see probe_rss.py)

Raw output: raw/live/<source>/<UTC timestamp>.xml, response bytes untouched.
Analyse with: poetry run python spikes/news_sources/compare.py --live

Run once:            poetry run python spikes/news_sources/snapshot_live.py
Scheduling commands: poetry run python spikes/news_sources/snapshot_live.py --how-to-schedule
(This script never installs a scheduler itself.)
"""

import sys
import time

import requests

from common import HEADERS, HERE, RAW_DIR, run_stamp

FEEDS = {
    "rss_et": "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms",
    "nse_rss": "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
    "rss_bs": "https://www.business-standard.com/rss/markets-106.rss",
}
REPO = HERE.parents[1]
LABEL = "local.mosaic-drishti.news-snapshot"


def snapshot() -> int:
    stamp = run_stamp()
    failures = 0
    for i, (source, url) in enumerate(FEEDS.items()):
        if i:
            time.sleep(3)
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
        except requests.RequestException as e:
            print(f"{stamp} {source}: ERROR {type(e).__name__}: {e}")
            failures += 1
            continue
        d = RAW_DIR / "live" / source
        d.mkdir(parents=True, exist_ok=True)
        ext = "xml" if r.ok else "error.txt"
        (d / f"{stamp}.{ext}").write_bytes(r.content)
        print(f"{stamp} {source}: HTTP {r.status_code}, {len(r.content)} bytes")
        failures += not r.ok
    return 1 if failures else 0


def how_to_schedule() -> None:
    py = sys.executable  # the Poetry env's interpreter, so the schedule doesn't depend on PATH
    script = HERE / "snapshot_live.py"
    log = RAW_DIR / "live" / "snapshot.log"
    plist = f"~/Library/LaunchAgents/{LABEL}.plist"
    print(f"""Two trading days ~ 48 h at one snapshot every 2 h = 25 runs.

Option A - a loop in a terminal you leave open (caffeinate keeps the Mac awake):

  cd "{REPO}" && caffeinate -i zsh -c 'for i in $(seq 1 25); do "{py}" "{script}"; sleep 7200; done' 2>&1 | tee -a "{log}"

Option B - launchd (runs every 2 h while you're logged in; remove it after 2 trading days):

  mkdir -p "{log.parent}"
  cat > {plist} <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key><array><string>{py}</string><string>{script}</string></array>
  <key>WorkingDirectory</key><string>{REPO}</string>
  <key>StartInterval</key><integer>7200</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
PLIST
  launchctl bootstrap gui/$(id -u) {plist}

  # after 2 trading days:
  launchctl bootout gui/$(id -u)/{LABEL} && rm {plist}

launchd skips runs while the Mac sleeps; the gaps show up in compare.py --live.""")


if __name__ == "__main__":
    if "--how-to-schedule" in sys.argv:
        how_to_schedule()
        sys.exit(0)
    sys.exit(snapshot())
