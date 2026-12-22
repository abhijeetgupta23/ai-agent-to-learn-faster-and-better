"""Issue #231: the email box on the passed screen, and the pages the emailed links open.

The page's own script runs in Node against the fake browser of #189 (tests/page_dom_189.js),
with a fake server; no network, no model calls.
"""

import json

import src.server.app as app_mod

from test_judge_gate_189_page import FAILING, PASSING, SUBMIT, node, play

USER = "learner-231"
ADDRESS = "zzpage231@example.com"
QUESTION = "QUESTION_231: what should a refund tool check first?"
STORAGE = {"lf_learner_id": USER}

HELPERS = """
const shown = el => { for (let n = el; n; n = n.parentNode) if (n.hidden || (n.style && n.style.display === "none")) return false; return true; };
const posted = end => page.calls.filter(c => c.method === "POST" && c.url.endsWith("/agent/reminders/" + end));
const emailBox = () => document.getElementById("remind").querySelector("input");
const save = async address => {
  emailBox().value = address;
  emailBox().dispatchEvent(page.event("input"));
  await page.click("remind-save");
  await page.tick();
};
"""


def passed_screen(scenario, **server):
    server.setdefault("run", PASSING)
    server.setdefault("submit", {"passed": True})
    server.setdefault("reminders_email", {"status": "sent"})
    return play(SUBMIT + HELPERS + scenario, storage=STORAGE, **server)


@node
def test_the_passed_screen_offers_an_optional_email_box_with_save_and_skip():
    got = passed_screen("""
    return { box: page.shown("remind"), input: shown(emailBox()),
             save: page.byId("remind-save").textContent.trim(),
             skip: page.byId("remind-skip").textContent.trim(),
             both: page.shown("remind-save") && page.shown("remind-skip"),
             next: page.shown("next-milestone"), sent: posted("email").length };
    """)
    assert got == {"box": True, "input": True, "save": "Email me when it's due", "skip": "Skip",
                   "both": True, "next": True, "sent": 0}


@node
def test_there_is_no_email_box_before_a_pass_or_after_a_miss():
    scenario = """
    await page.open();
    await page.click("run");
    const before = page.shown("remind");
    page.type("submit-why", "because");
    await page.click("submit-milestone");
    return { exists: !!page.byId("remind"), before, after: page.shown("remind") };
    """
    got = play(scenario, run=PASSING, submit={"passed": False, "reason": "Not there yet."},
               storage=STORAGE)
    assert got == {"exists": True, "before": False, "after": False}
    got = play(scenario, run=FAILING, submit={"passed": False, "reason": "x"}, storage=STORAGE)
    assert got == {"exists": True, "before": False, "after": False}


@node
def test_skip_closes_the_box_and_sends_nothing():
    got = passed_screen("""
    await page.click("remind-skip");
    return { box: page.shown("remind"), sent: posted("email").length, next: page.shown("next-milestone") };
    """)
    assert got == {"box": False, "sent": 0, "next": True}


@node
def test_saving_asks_to_check_the_inbox_and_never_shows_the_address_in_full():
    got = passed_screen(f"""
    await save({json.dumps(ADDRESS)});
    const inputs = document.body.querySelectorAll("input").filter(shown).map(i => i.value);
    return {{ sent: posted("email").map(c => c.body), text: page.visible(), inputs }};
    """)
    assert got["sent"] == [{"user_id": USER, "email": ADDRESS}]
    assert "Check your inbox to confirm" in got["text"]
    assert ADDRESS not in got["text"] and ADDRESS not in got["inputs"]


@node
def test_a_refused_email_shows_the_plain_message():
    said = "That doesn't look like an email address"
    got = passed_screen("""
    await save("nonsense");
    return { text: page.visible(), box: page.shown("remind") && shown(emailBox()) };
    """, reminders_email={"detail": said}, reminders_email_status=400)
    assert said in got["text"] and got["box"] is True
    assert "Check your inbox" not in got["text"]


def from_link(kind, scenario, **server):
    server.setdefault("hash", f"#{kind}=KEY_231")
    head = "await page.tick(); await page.tick(); await page.tick();" + HELPERS
    return play(head + scenario, **server)


@node
def test_a_confirm_link_is_posted_once_and_cleared_from_the_address_bar():
    got = from_link("confirm", 'return { sent: posted("confirm").map(c => c.body), hash: page.hash() };',
                    reminders_confirm={"status": "confirmed"}, storage=STORAGE)
    assert got["sent"] == [{"key": "KEY_231"}]
    assert "KEY_231" not in got["hash"]


@node
def test_a_check_in_link_opens_the_check_in_on_a_browser_that_never_saw_the_learner():
    checkins = {"checkins": [{"piece_id": "refund_tool", "concept_ids": ["tool_routing"],
                              "due_at": "2026-01-01T00:00:00+00:00"}]}
    got = from_link("checkin", """
    await page.tick(); await page.tick(); await page.tick();
    return { sent: posted("open").map(c => c.body), hash: page.hash(), screen: page.shown("checkin"),
             text: page.visible(), asked: page.calls.filter(c => c.url.endsWith("/question")).map(c => c.body) };
    """, reminders_open={"user_id": USER}, checkins=checkins,
                    checkin_question={"question": QUESTION},
                    courses=[{"id": "support_bot", "title": "Build a support bot's tools"}],
                    view=app_mod._course("support_bot").public_view())
    assert got["sent"] == [{"key": "KEY_231"}]
    assert "KEY_231" not in got["hash"]
    assert got["screen"] is True and QUESTION in got["text"]
    assert got["asked"] == [{"user_id": USER}]


@node
def test_a_stop_link_offers_stop_emails_and_needs_no_sign_in():
    got = from_link("stop", """
    const button = document.body.querySelectorAll("button").filter(shown)
      .find(b => b.textContent.trim() === "Stop emails");
    if (button) { button.click(); await page.tick(); await page.tick(); }
    return { button: !!button, sent: posted("unsubscribe").map(c => c.body), hash: page.hash() };
    """, reminders_unsubscribe={"status": "stopped"})
    assert got["button"] is True
    assert got["sent"] and all(b == {"key": "KEY_231"} for b in got["sent"])
    assert "KEY_231" not in got["hash"]
