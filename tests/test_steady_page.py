"""Nothing on the page moves by itself (D-072): static checks on what the click film showed."""

import re
from pathlib import Path

VISUAL = Path(__file__).resolve().parent.parent / "docs" / "visual"
HTML = (VISUAL / "index.html").read_text(encoding="utf-8")
PAGES = {n: (VISUAL / n).read_text(encoding="utf-8") for n in ("index.html", "lab.html", "note.html", "you.html", "shift.html", "street.html", "window.html")}


def _fn(name):
    body = HTML[HTML.index(f"function {name}("):]
    return body[: body.index("\n}\n")]


def test_the_subjects_are_in_the_page_and_match_the_list_the_code_uses():
    chips = re.findall(r'class="chip" data-domain="([a-z_]+)"[^>]*>([^<]+)<span class="idea-count">(\d+) ideas', HTML)
    block = re.search(r"DOMAINS\s*=\s*\[(.*?)\];", HTML, re.S).group(1)
    assert chips and chips == re.findall(r'id: "([a-z_]+)", label: "([^"]+)", ideas: (\d+)', block)


def test_a_new_lesson_never_scrolls_the_page_down_to_its_answer_box():
    assert "scrollIntoView" not in _fn("addRespond")
    assert 'scrollIntoView({ block: "start" })' in _fn("renderLesson")


def test_the_menu_is_last_in_the_bar_and_its_links_never_come_and_go():
    header = HTML[HTML.index("<header>"): HTML.index("</header>")]
    assert header.index('id="session-ctl"') < header.index('aria-label="Main"')
    assert "nav-replays\").hidden" not in HTML


def test_late_parts_have_their_place_kept():
    for rule in ("main { min-height:", ".doors[hidden]", "#results-host:has([data-wait])", ".map-slot {",
                 "#plan-host[hidden]"):
        assert rule in HTML, rule
    assert ".stage:empty" in PAGES["lab.html"]


def test_every_page_has_the_same_bar_and_ground():
    for name, page in PAGES.items():
        assert '<meta name="theme-color" content="#0e1920"' in page, name
        assert re.search(r"(--paper|--night): #14212a", page), name
        assert "calc((100vw - 1512px) / 2 + var(--gutter))" in page, name
        for words in ("Learn Faster", "Watch a lesson", "How we test it"):
            assert words in page, (name, words)


def test_fonts_are_kept_by_the_browser_so_letters_do_not_change_shape_on_every_page():
    from fastapi.testclient import TestClient

    from src.server.app import app

    client = TestClient(app)
    font = client.get("/visual/fonts/fraunces-latin-700-normal.woff2")
    assert font.status_code == 200 and "immutable" in font.headers["cache-control"]
    assert client.get("/visual/").headers["cache-control"] == "no-cache"  # a deploy still shows at once


def test_the_tutor_column_grows_with_the_outer_edge_on_a_very_wide_screen():  # Codex, PR 297
    for rule in (".work", ".split"):
        track = re.search(re.escape(rule) + r" \{ display: grid; grid-template-columns: ([^;]+);", HTML).group(1)
        assert "var(--edge) - var(--gutter)" in track, rule


def test_a_link_to_the_recorded_lessons_wins_over_reopening_a_saved_one():  # Codex, PR 297
    start = HTML[HTML.index("const openedCourse = savedCourse();"):]
    assert start.index('location.hash === "#replays"') < start.index("restoreCourse(openedCourse)")
