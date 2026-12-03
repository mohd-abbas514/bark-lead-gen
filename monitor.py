import argparse
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import time

# ==============================================================================
# ⚙️ USER CONFIGURATION SETTINGS (CHANGE AS DESIRED)
# ==============================================================================

# 1. Number of pages to scrape on each check:
#    - Set to 1 to check only the newest leads (Page 1)
#    - Set to 2, 3, etc. to scan deeper into recent leads
PAGES_TO_SCRAPE = 1   # <--- [CHANGE THIS NUMBER FOR MORE OR LESS PAGES]

# 2. How often to run the check (in minutes):
CHECK_INTERVAL_MINUTES = 10   # <--- [CHANGE THIS TO CHECK FASTER OR SLOWER]

# 3. Silent browser mode:
#    - True  = Chrome runs silently in background (invisible)
#    - False = Chrome window pops up so you can see it working
HEADLESS_BROWSER = False  # <--- [True = Silent in background, False = Visible]

# ==============================================================================


def send_windows_notification(title: str, message: str):
    """Trigger a native Windows 10/11 Toast Notification and audio alert."""
    try:
        # Clean text for PowerShell command line
        clean_title = title.replace('"', "'").replace("\n", " ")
        clean_msg = message.replace('"', "'").replace("\n", " ")
        ps_script = f'''
        [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
        $template = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
        $textNodes = $template.GetElementsByTagName("text")
        $textNodes.Item(0).AppendChild($template.CreateTextNode("{clean_title}")) > $null
        $textNodes.Item(1).AppendChild($template.CreateTextNode("{clean_msg}")) > $null
        $toast = [Windows.UI.Notifications.ToastNotification]::new($template)
        [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("Bark Leads").Show($toast)
        '''
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, timeout=5)
    except Exception:
        pass

    # Play system notification chime
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass


def count_leads(file_path: Path) -> int:
    """Read the number of leads currently in the dataset."""
    if not file_path.exists():
        return 0
    try:
        content = file_path.read_text(encoding="utf-8").strip()
        if not content:
            return 0
        data = json.loads(content)
        return len(data) if isinstance(data, list) else 0
    except Exception:
        return 0


def get_latest_leads(file_path: Path, count: int):
    """Retrieve the newest N leads added to the file."""
    if not file_path.exists() or count <= 0:
        return []
    try:
        content = file_path.read_text(encoding="utf-8").strip()
        data = json.loads(content)
        if isinstance(data, list):
            return data[-count:]
    except Exception:
        pass
    return []


def main():
    parser = argparse.ArgumentParser(description="Bark Leads Scheduled Background Monitor")
    parser.add_argument(
        "--pages", "-p",
        type=int,
        default=PAGES_TO_SCRAPE,
        help=f"Number of pages to scrape per check (default: {PAGES_TO_SCRAPE})",
    )
    parser.add_argument(
        "--interval", "-i",
        type=int,
        default=CHECK_INTERVAL_MINUTES,
        help=f"Check interval in minutes (default: {CHECK_INTERVAL_MINUTES})",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        default=HEADLESS_BROWSER,
        help="Run browser in headless background mode",
    )
    args = parser.parse_args()

    pages = max(1, args.pages)
    interval_sec = max(60, args.interval * 60)
    headless = args.headless

    # Ensure PID file exists so Stop script can kill this process cleanly
    pid_file = Path("data/monitor.pid")
    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    dataset_path = Path("data/input/scraped_all_leads.json")
    if not dataset_path.exists() and Path("data/scraped_all_leads.json").exists():
        dataset_path = Path("data/scraped_all_leads.json")

    print("\n" + "=" * 65)
    print("           🔔 BARK LEADS BACKGROUND MONITOR STARTED")
    print("=" * 65)
    print(f"📄 Pages per check:     {pages} page(s) (configured at top of monitor.py)")
    print(f"⏱️ Check interval:      Every {args.interval} minute(s)")
    print(f"👻 Browser mode:        {'Silent (Headless)' if headless else 'Visible Chrome window'}")
    print(f"📁 Target dataset:      {dataset_path}")
    print(f"🛑 To stop:             Double-click 'Stop Bark Monitor.bat' or press Ctrl+C")
    print("=" * 65 + "\n")

    check_num = 0

    try:
        while True:
            check_num += 1
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"\n[{now_str}] 🚀 Check #{check_num}: Scanning top {pages} page(s)...")

            leads_before = count_leads(dataset_path)

            # Build scraper command
            cmd = [sys.executable, "scraper.py", "--pages", str(pages)]
            if headless:
                cmd.append("--headless")

            proc = subprocess.run(cmd)

            leads_after = count_leads(dataset_path)
            new_leads_count = max(0, leads_after - leads_before)

            if new_leads_count > 0:
                new_items = get_latest_leads(dataset_path, new_leads_count)
                lead_summaries = []
                for item in new_items[:3]:
                    name = item.get("buyer_share_name") or "New Buyer"
                    title = item.get("project_title") or "Lead"
                    city = item.get("city_string") or ""
                    lead_summaries.append(f"• {name} - {title} ({city})")

                summary_text = "\n".join(lead_summaries)
                if len(new_items) > 3:
                    summary_text += f"\n(+{len(new_items) - 3} more)"

                print(f"\n🎉 [{datetime.datetime.now().strftime('%H:%M:%S')}] FOUND {new_leads_count} NEW UNIQUE LEAD(S)!")
                print(summary_text)

                # Send Windows Notification & Sound
                toast_title = f"🚨 Bark Monitor: {new_leads_count} New Lead(s)!"
                toast_msg = summary_text.replace("\n", " | ")
                send_windows_notification(toast_title, toast_msg)

            else:
                print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] ✅ No new leads on this check (Total saved: {leads_after}).")

            next_run = datetime.datetime.now() + datetime.timedelta(seconds=interval_sec)
            print(f"💤 Sleeping for {args.interval} minutes. Next check at {next_run.strftime('%H:%M:%S')}...")
            time.sleep(interval_sec)

    except KeyboardInterrupt:
        print("\n\n🛑 Monitor stopped by user.")
    finally:
        if pid_file.exists():
            try:
                pid_file.unlink()
            except Exception:
                pass


if __name__ == "__main__":
    main()
