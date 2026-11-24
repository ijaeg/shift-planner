"""Takes the seven WP-03 README screenshots of the click dummy.

Modelled on the Sprint 3 script
``~/projects/turing-college/ijager-AE.AFA.updated0209.3.6/scripts/take_screenshots_wp16b.py``:
same helper shapes (``open_expander``/``scroll_main_to_top``/``hide_popups``/``shot``), adapted
to this app's scripted button flow. Playwright is NOT a project dependency; it runs via
``uv run --with playwright``, exactly as in Sprint 3.

Start the app first, on its own port:

    uv run streamlit run spikes/ux_dummy/app.py --server.port 8512 --server.headless true

Then, from the project root:

    uv run --with playwright python spikes/ux_dummy/take_screenshots.py

The first time, Playwright needs its browser:

    uv run --with playwright playwright install chromium

Drives the same three click paths as smoke_paths.py (fresh page load per path, exactly like
``_fresh()`` there) and saves the seven files the README lists:
    s1-1-ask-times.png     after the first user message, agent asking for event times
    s1-4-pending.png       pending-change panel, before/after table for v1
    s1-5-published.png     published v1 grid with the warnings box
    s2-2-candidates.png    agent's ranked candidate list
    s2-4-diff.png          pending-change panel, minimal diff for v2
    s4-2-conflict.png      agent's HR-8 conflict message + session conflict warning box
    s4-3-wayout.png        pending-change panel for the external way out

Buttons are located by their Streamlit key wrapper (``.st-key-<key> button``), not by label
text, since the label text is itself part of what the screenshots document. Scenarios are
switched via the sidebar radio. For s1-5-published, the Hours expander is opened only if the
Warnings box stays in the viewport afterwards; otherwise it is left closed (it pushes Warnings
out of view at this viewport size).
"""

from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import Locator, Page, sync_playwright

VIEWPORT = {"width": 1600, "height": 1000}

SCREENSHOT_NAMES = [
    "s1-1-ask-times.png",
    "s1-4-pending.png",
    "s1-5-published.png",
    "s2-2-candidates.png",
    "s2-4-diff.png",
    "s4-2-conflict.png",
    "s4-3-wayout.png",
]


def open_expander(page: Page, title: str, root: str = "body", index: int = 0) -> None:
    """Opens the ``index``-th expander whose title starts with ``title`` (if closed)."""
    expander = (
        page.locator(f'{root} [data-testid="stExpander"]')
        .filter(has=page.locator("summary", has_text=title))
        .nth(index)
    )
    details = expander.locator("details")
    if details.count() == 0 or details.get_attribute("open") is None:
        expander.locator("summary").click()
        page.wait_for_timeout(400)


def scroll_main_to_top(page: Page) -> None:
    page.evaluate(
        """() => {
            window.scrollTo(0, 0);
            const side = document.querySelector('[data-testid="stSidebar"]');
            document.querySelectorAll('*').forEach(e => {
                if (e.scrollTop > 0 && !(side && side.contains(e))) e.scrollTop = 0;
            });
        }"""
    )
    page.wait_for_timeout(300)


#: Text of Streamlit's own pop-ups that do not belong in the screenshots.
POPUP_TEXTS = ("Help agents write better apps",)


def hide_popups(page: Page) -> None:
    """Hides floating Streamlit notices (same trick as the Sprint 2/3 template):
    for the innermost element containing one of POPUP_TEXTS, hides the largest
    ancestor that contains no part of the app itself."""
    page.evaluate(
        """(texts) => {
            const app = '[data-testid="stMain"], [data-testid="stSidebar"], '
                + '[data-testid="stChatInput"], [data-testid="stHeader"], section.main';
            const has = (e) => texts.some(t => (e.innerText || '').includes(t));
            for (const el of document.querySelectorAll('body *')) {
                if (!has(el) || [...el.children].some(has)) continue;
                if (el.closest(app)) continue;
                let target = el;
                while (target.parentElement && target.parentElement !== document.body
                       && !target.parentElement.querySelector(app)) {
                    target = target.parentElement;
                }
                target.style.display = 'none';
            }
        }""",
        list(POPUP_TEXTS),
    )


def shot(page: Page, out: Path, name: str, *, full_page: bool = False) -> None:
    """Saves one screenshot, without Streamlit pop-ups."""
    hide_popups(page)
    page.wait_for_timeout(200)
    path = out / name
    page.screenshot(path=str(path), full_page=full_page)
    print(f"saved {path}")


# --- app-specific helpers ----------------------------------------------------


def disable_animations(page: Page) -> None:
    """Streamlit fades/slides new chat messages and buttons in; mid-transition
    elements can visually overlap an already-screenshotted layout. Disabling
    CSS transitions/animations makes each new element land at its final
    position immediately, instead of relying on a guessed settle delay."""
    page.add_style_tag(
        content=(
            "*, *::before, *::after { transition: none !important; animation: none !important; }"
        )
    )


def goto_fresh(page: Page, url: str) -> None:
    """A full page load starts a brand-new Streamlit session (fresh session
    state), matching smoke_paths.py's ``_fresh()``."""
    page.goto(url)
    page.wait_for_selector('[data-testid="stSidebar"]', timeout=30_000)
    disable_animations(page)
    page.wait_for_timeout(800)


def click_key(page: Page, key: str) -> None:
    page.locator(f".st-key-{key} button").click()
    page.wait_for_timeout(500)


def select_scenario(page: Page, label: str) -> None:
    page.locator('[data-testid="stSidebar"]').get_by_text(label, exact=True).click()
    page.wait_for_timeout(800)


def wait_for_text(page: Page, text: str, timeout: int = 15_000) -> Locator:
    locator = page.get_by_text(text, exact=False).first
    locator.wait_for(timeout=timeout)
    return locator


def in_viewport(page: Page, locator: Locator) -> bool:
    box = locator.bounding_box()
    if box is None:
        return False
    viewport_height = page.viewport_size["height"]
    return box["y"] < viewport_height and box["y"] + box["height"] > 0


def open_hours_if_warnings_stay_visible(page: Page) -> None:
    """FR-17's Hours expander and Warnings box compete for the same viewport
    at this size: open Hours only if Warnings is still visible afterwards,
    otherwise leave it closed (per the WP-03 screenshot instructions)."""
    warnings_heading = page.get_by_text("Warnings", exact=True).first
    warnings_heading.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    assert in_viewport(page, warnings_heading), "Warnings box not visible even before opening Hours"

    open_expander(page, "Hours")
    page.wait_for_timeout(300)
    if not in_viewport(page, warnings_heading):
        open_expander(page, "Hours")  # toggle closed again
        page.wait_for_timeout(300)
        warnings_heading.scroll_into_view_if_needed()
        page.wait_for_timeout(200)


# --- the three click paths ---------------------------------------------------


def shots_s1(page: Page, url: str, out: Path) -> None:
    goto_fresh(page, url)
    scroll_main_to_top(page)

    click_key(page, "s1_1")
    wait_for_text(page, "What time does the Saturday event start and end?")
    scroll_main_to_top(page)
    shot(page, out, "s1-1-ask-times.png")

    click_key(page, "s1_2")
    pending = wait_for_text(page, "Pending change:")
    pending.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    shot(page, out, "s1-4-pending.png")

    click_key(page, "confirm_pending")
    wait_for_text(page, "published v1")
    open_hours_if_warnings_stay_visible(page)
    shot(page, out, "s1-5-published.png")


def shots_s2(page: Page, url: str, out: Path) -> None:
    goto_fresh(page, url)
    select_scenario(page, "S-2 Absence")
    wait_for_text(page, "published v1")

    click_key(page, "s2_1")
    candidates = wait_for_text(page, "Candidates:")
    candidates.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    shot(page, out, "s2-2-candidates.png")

    click_key(page, "s2_top")
    pending = wait_for_text(page, "Pending change:")
    pending.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    shot(page, out, "s2-4-diff.png")


def shots_s4(page: Page, url: str, out: Path) -> None:
    goto_fresh(page, url)
    select_scenario(page, "S-4 Infeasible plan")
    wait_for_text(page, "published v1")

    click_key(page, "s4_1")
    wait_for_text(page, "No compliant plan")
    conflict_heading = wait_for_text(page, "Session conflict warnings")
    conflict_heading.scroll_into_view_if_needed()
    page.wait_for_timeout(300)
    shot(page, out, "s4-2-conflict.png")

    click_key(page, "s4_ext")
    pending = wait_for_text(page, "Pending change:")
    pending.scroll_into_view_if_needed()
    page.wait_for_timeout(200)
    shot(page, out, "s4-3-wayout.png")


def main() -> int:
    parser = argparse.ArgumentParser(description="WP-03 README screenshots (S-1, S-2, S-4).")
    parser.add_argument("--url", default="http://localhost:8512")
    parser.add_argument("--out", type=Path, default=Path(__file__).resolve().parent / "screenshots")
    parser.add_argument("--show", action="store_true", help="show the browser window")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.show)
        page = browser.new_page(viewport=VIEWPORT)

        shots_s1(page, args.url, args.out)
        shots_s2(page, args.url, args.out)
        shots_s4(page, args.url, args.out)

        browser.close()

    missing = [name for name in SCREENSHOT_NAMES if not (args.out / name).exists()]
    if missing:
        print(f"missing screenshots: {missing}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
