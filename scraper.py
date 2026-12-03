import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from urllib.parse import quote

import nodriver as uc


def load_or_prompt_credentials():
    """Load BARK_EMAIL and BARK_PASSWORD from .env, or prompt user and offer to save."""
    env_path = Path(".env")
    bark_email = os.getenv("BARK_EMAIL", "").strip()
    bark_password = os.getenv("BARK_PASSWORD", "").strip()

    if env_path.exists() and (not bark_email or not bark_password):
        for line in env_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            if k == "BARK_EMAIL" and not bark_email:
                bark_email = v
            elif k == "BARK_PASSWORD" and not bark_password:
                bark_password = v

    if not bark_email or not bark_password:
        print("\n🔑 Bark Auto-Login Configuration:")
        print("Credentials not found in .env. Enter them once below to automate login:")
        try:
            if not bark_email:
                bark_email = input("Bark Email: ").strip()
            if not bark_password:
                bark_password = input("Bark Password: ").strip()

            if bark_email and bark_password:
                save = input("Save credentials to .env for future runs? [Y/n]: ").strip().lower()
                if save != "n":
                    with open(env_path, "a", encoding="utf-8") as f:
                        f.write(f"\nBARK_EMAIL={bark_email}\nBARK_PASSWORD={bark_password}\n")
                    print("✅ Credentials saved to .env!\n")
        except (EOFError, KeyboardInterrupt):
            pass

    return bark_email, bark_password


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Bark Leads Standalone Scraper (Standalone script, no project dependencies)"
    )
    parser.add_argument(
        "--pages", "-p",
        type=int,
        default=None,
        help="Number of pages to scrape (e.g. 5, 10, 20). If omitted or 0, scrapes ALL leads.",
    )
    parser.add_argument(
        "--all", "-a",
        action="store_true",
        help="Scrape ALL available leads until the last page.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run browser in background headless mode (invisible)",
    )
    parser.add_argument(
        "--output", "-o",
        type=Path,
        default=None,
        help="Path to JSON file (default: data/input/scraped_all_leads.json or data/scraped_all_leads.json)",
    )
    return parser.parse_args()


def get_target_output_path(custom_output: Path = None) -> Path:
    if custom_output is not None:
        return custom_output

    primary = Path("data/input/scraped_all_leads.json")
    secondary = Path("data/scraped_all_leads.json")

    if primary.exists():
        return primary
    if secondary.exists():
        return secondary
    return primary


def get_requested_pages(args_pages: int = None, scrape_all: bool = False) -> float:
    if scrape_all:
        return float("inf")
    if args_pages is not None:
        return float("inf") if args_pages <= 0 else float(args_pages)

    print("\n" + "=" * 55)
    print("           BARK LEADS STANDALONE SCRAPER")
    print("=" * 55)
    try:
        user_input = input(
            "How many pages do you want to scrape?\n"
            "-> Press ENTER (or type 'all') to scrape ALL leads: "
        ).strip().lower()

        if not user_input or user_input in ("all", "0", "max"):
            print("🚀 Selected mode: Scrape ALL leads until the last page.")
            return float("inf")

        pages = int(user_input)
        if pages <= 0:
            print("🚀 Selected mode: Scrape ALL leads until the last page.")
            return float("inf")
        return float(pages)
    except (ValueError, EOFError, KeyboardInterrupt):
        print("🚀 Defaulting to: Scrape ALL leads.")
        return float("inf")


async def main():
    args = parse_arguments()
    max_rounds = get_requested_pages(args.pages, args.all)
    output_path = get_target_output_path(args.output)

    # 1. Load existing leads to guarantee NO DUPLICATES
    existing_leads = []
    seen_ids = set()

    if output_path.exists():
        try:
            content = output_path.read_text(encoding="utf-8").strip()
            if content:
                data = json.loads(content)
                if isinstance(data, list):
                    existing_leads = data
            for item in existing_leads:
                pid = item.get("project_id")
                if pid:
                    seen_ids.add(pid)
            print(f"📁 Existing leads loaded: {len(existing_leads)} (Unique IDs: {len(seen_ids)})")
        except Exception as err:
            print(f"⚠️ Warning: Could not read existing dataset ({err}). Starting fresh.")
            existing_leads = []
    else:
        print(f"📁 Target file '{output_path}' not found yet. A new dataset will be created.")

    # 2. Check credentials for automated login
    bark_email, bark_password = load_or_prompt_credentials()

    # 3. Launch Browser in clean stealth mode (bypasses CloudFront WAF)
    print("\nStarting stealth browser...")
    browser = await uc.start(headless=args.headless)
    page = await browser.get("https://www.bark.com/sellers/dashboard/")

    print("Checking login status...")
    jwt = None
    last_action = ""

    # Verified 3-step login logic:
    # 1. Click "Use password instead"
    # 2. Fill pwInput (#pw-loginId) and passInput inside the password form
    # 3. Click the "Login" button specifically inside the password form
    js_autologin = f"""
    (() => {{
        const email = {json.dumps(bark_email)};
        const password = {json.dumps(bark_password)};

        // 1. If not on password screen yet, click "Use password instead"
        const pwInput = document.querySelector('input#pw-loginId');
        if (!pwInput || pwInput.offsetParent === null) {{
            const btn = Array.from(document.querySelectorAll('button, a')).find(b => 
                (b.innerText || b.textContent || '').trim().toLowerCase().includes('use password')
            );
            if (btn) {{
                btn.click();
                return 'clicked_use_password_instead';
            }}
            return 'waiting_for_password_link';
        }}

        // 2. We are on password screen: locate inputs and enclosing form
        const passInput = document.querySelector('input[type="password"]');
        const form = pwInput.closest('form');

        let emailReady = false;
        if (pwInput && email) {{
            if (pwInput.value !== email) {{
                pwInput.focus();
                pwInput.value = email;
                pwInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
                pwInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }}
            emailReady = (pwInput.value === email);
        }}

        let passReady = false;
        if (passInput && password) {{
            if (passInput.value !== password) {{
                passInput.focus();
                passInput.value = password;
                passInput.dispatchEvent(new Event('input', {{ bubbles: true }}));
                passInput.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }}
            passReady = (passInput.value === password);
        }}

        // 3. Click the submit button inside the PASSWORD form
        if (emailReady && passReady && form) {{
            const loginBtn = form.querySelector('button[type="submit"], button.bark-btn-primary')
                          || Array.from(form.querySelectorAll('button')).find(b => (b.innerText || '').trim().toLowerCase() === 'login');
            if (loginBtn) {{
                loginBtn.click();
                return 'submitted_login_form (Login button in password form)';
            }}
        }}

        return 'filling_password_form';
    }})();
    """

    for _ in range(60):
        await asyncio.sleep(1.5)
        try:
            # Check if JWT is already available
            jwt = await page.evaluate("window.Bark && window.Bark.ENV && window.Bark.ENV.JWT")
            if jwt:
                print("✅ Logged in successfully!")
                break

            if bark_email and bark_password:
                action = await page.evaluate(js_autologin)
                if action and action != "waiting_for_password_link" and action != last_action:
                    print(f"   🤖 Auto-login: {action}")
                    last_action = action
        except Exception:
            pass
        except Exception:
            pass

    if not jwt:
        print("❌ Login timed out (90 seconds).")
        browser.stop()
        return

    # 3. API Fetch Function using browser session
    async def fetch_with_cursor(cursor=None):
        base_url = (
            "https://api.bark.com/seller/barks/"
            "?show_filter_counts=1&sort_by%5B%5D=newest&date%5B%5D=all&loid%5B%5D=any"
        )
        if cursor:
            encoded = quote(cursor, safe="")
            url = f"{base_url}&next_page={encoded}"
        else:
            url = base_url

        js_script = f"""
        window._leads_result = null;
        (async () => {{
            try {{
                const response = await fetch('{url}', {{
                    method: 'GET',
                    headers: {{
                        'Authorization': 'Bearer ' + window.Bark.ENV.JWT,
                        'Accept': 'application/vnd.bark.v2+json',
                        'x-bes-token': '5a47la0tfet0c7wa3k2brc7ad9da7dl0'
                    }}
                }});
                const data = await response.json();
                window._leads_result = JSON.stringify({{ status: response.status, data: data }});
            }} catch (e) {{
                window._leads_result = JSON.stringify({{ status: 'error', message: e.toString() }});
            }}
        }})();
        """
        await page.evaluate(js_script)

        for _ in range(15):
            await asyncio.sleep(1)
            result_str = await page.evaluate("window._leads_result")
            if result_str:
                return json.loads(result_str)
        return None

    # 4. Multi-page Cursor Loop with Deduplication
    target_str = "ALL available" if max_rounds == float("inf") else f"{int(max_rounds)}"
    print(f"\n🚀 Starting scrape: Target = {target_str} page(s)...")
    newly_scraped = []
    total_duplicates_skipped = 0
    cursor = None
    round_num = 0

    while round_num < max_rounds:
        round_num += 1
        cursor_label = (cursor[:40] + "...") if cursor else "INITIAL (Page 1)"
        page_label = f"Page {round_num}" if max_rounds == float("inf") else f"Page {round_num}/{int(max_rounds)}"
        print(f"\n--- {page_label} | cursor: {cursor_label} ---")

        res = await fetch_with_cursor(cursor)
        if not res:
            print("❌ No response received from Bark API.")
            break

        status = res.get("status")
        if status != 200:
            print(f"❌ HTTP {status}: {res.get('data')}")
            break

        data = res.get("data", {}).get("data", {})
        items = data.get("items", [])
        next_cursor = data.get("next_page")

        print(f"  Items on this page: {len(items)}")
        if not items:
            print("✅ No more items available on Bark. Finished early.")
            break

        page_new = 0
        page_dupes = 0
        for lead in items:
            pid = lead.get("project_id")
            if pid and pid in seen_ids:
                page_dupes += 1
                total_duplicates_skipped += 1
            else:
                if pid:
                    seen_ids.add(pid)
                newly_scraped.append(lead)
                page_new += 1

        print(f"  -> Added {page_new} new unique lead(s) (skipped {page_dupes} duplicates).")
        print(f"  -> Total dataset size will be: {len(existing_leads) + len(newly_scraped)}")

        if not next_cursor:
            print("✅ Reached the last page (no next_page cursor).")
            break

        if page_new == 0 and cursor == next_cursor:
            print("❌ Cursor did not advance and no new items found. Stopping.")
            break

        cursor = next_cursor
        await asyncio.sleep(1.5)

    # 5. Summary and Persistence
    print(f"\n{'=' * 60}")
    print("🎉 SCRAPE FINISHED")
    print(f"Pages requested:        {target_str}")
    print(f"Pages scanned:          {round_num}")
    print(f"Pre-existing leads:     {len(existing_leads)}")
    print(f"Newly added leads:      {len(newly_scraped)}")
    print(f"Duplicates prevented:   {total_duplicates_skipped}")
    print(f"Total leads in dataset: {len(existing_leads) + len(newly_scraped)}")
    print(f"{'=' * 60}")

    if newly_scraped:
        all_leads = existing_leads + newly_scraped
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(all_leads, f, indent=2, ensure_ascii=False)
        print(f"\n✅ Saved {len(newly_scraped)} new unique leads to: {output_path}")
        print(f"✅ Total leads in file: {len(all_leads)}")
        print(f"✅ File size: {len(json.dumps(all_leads)) / 1024:.2f} KB")
    else:
        print(f"\nℹ️ No new leads were added (all {total_duplicates_skipped} leads scanned already exist in {output_path}).")
        print(f"ℹ️ '{output_path}' remains untouched with {len(existing_leads)} leads.")

    print("\nClosing browser in 5 seconds...")
    await asyncio.sleep(5)
    browser.stop()


if __name__ == "__main__":
    uc.loop().run_until_complete(main())
