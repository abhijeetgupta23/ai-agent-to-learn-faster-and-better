"""Issue #231: email a learner when their check-in is due (store, sender, routes, daily job).

Offline: no mail leaves (`smtplib.SMTP_SSL` is faked), every model call fails the test, and all
file state is in tmp_path. The new modules are imported inside helpers, so each test fails on its
own until they exist.
"""

import importlib
import itertools
import logging
import re
import smtplib
from datetime import datetime, timedelta, timezone
from email import message_from_string, policy
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import src.agent.judge as judge_mod
import src.server.app as app_mod
import src.server.guards as guards
from src import llm
from src.harness import cost, events, tracing
from src.memory.evidence import EvidenceStore
from src.schemas import SavedQuestion
from src.server.errors import ErrorLog

ROOT = Path(__file__).resolve().parents[1]
MS1, MS2 = "order_status_tool", "refund_tool"
MILESTONES = app_mod._course("support_bot").public_view()["milestones"]
TITLES = {m["id"]: m["title"] for m in MILESTONES}
TOKEN = "ops-token-231"
SENDER = "sender231@gmail.com"
PASSWORD = "app-password-231"
BAD_EMAIL = "That doesn't look like an email address"
NOT_SET_UP = "email not set up"
_ip = itertools.count(1)


class Mail:
    """Stands in for Gmail: keeps every accepted message; `fail` makes chosen sends raise."""

    def __init__(self):
        self.sent = []  # (recipients, EmailMessage)
        self.connections = []
        self.logins = []
        self.fail = None  # callable(recipient) -> exception or None

    def smtp(self, host="", port=0, *args, **kwargs):
        self.connections.append((host, port))
        mail = self

        class Server:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def ehlo(self, *a):
                pass

            def login(self, user, password, **kw):
                mail.logins.append((user, password))

            def quit(self):
                pass

            close = quit

            def send_message(self, msg, from_addr=None, to_addrs=None, *a, **kw):
                to = to_addrs or str(msg["To"])
                self._take([to] if isinstance(to, str) else list(to), msg.as_string())

            def sendmail(self, from_addr, to_addrs, msg, *a, **kw):
                to = [to_addrs] if isinstance(to_addrs, str) else list(to_addrs)
                self._take(to, msg.decode() if isinstance(msg, bytes) else msg)

            def _take(self, to, raw):
                for r in to:
                    error = mail.fail(r) if mail.fail else None
                    if error:
                        raise error
                mail.sent.append((to, message_from_string(raw, policy=policy.default)))

        return Server()

    def to(self, address):
        return [m for r, m in self.sent if any(address in x for x in r)]


def body(msg):
    parts = [p.get_content() for p in msg.walk() if p.get_content_maintype() == "text"]
    return "\n".join(parts)


def whole(msg):
    return str(msg["Subject"]) + "\n" + body(msg)


def link_keys(msg, kind):
    return set(re.findall(rf"https?://[^\s\"'<>]+/visual/#{kind}=([A-Za-z0-9_-]+)", body(msg)))


def link_key(msg, kind):
    found = link_keys(msg, kind)
    assert len(found) == 1, f"expected one #{kind}= link, got {found} in {body(msg)!r}"
    return found.pop()


@pytest.fixture(autouse=True)
def mail(monkeypatch, tmp_path):
    monkeypatch.setenv("ADAPTIVE_LEARNING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADAPTIVE_LEARNING_STORE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("SMTP_USER", SENDER)
    monkeypatch.setenv("SMTP_APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("OPS_CHECK_TOKEN", TOKEN)
    for name in ("REMINDER_FROM", "EVIDENCE_DUE_DAYS", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(guards, "DEMO_TOKEN", "")
    monkeypatch.setattr(cost, "DAILY", cost.DailySpend(tmp_path / "daily_spend.json"))
    monkeypatch.setattr(app_mod, "ERRORS", ErrorLog(tmp_path / "errors.jsonl"))
    box = Mail()
    monkeypatch.setattr(smtplib, "SMTP_SSL", box.smtp)

    def plain_smtp(*a, **k):
        raise AssertionError("mail must go over SMTP_SSL")

    monkeypatch.setattr(smtplib, "SMTP", plain_smtp)
    try:
        mod = importlib.import_module("src.server.email")
    except ImportError:  # before #231 is built
        pass
    else:
        if hasattr(mod, "SMTP_SSL"):
            monkeypatch.setattr(mod, "SMTP_SSL", box.smtp)
    return box


@pytest.fixture(autouse=True)
def model_calls(monkeypatch):
    """Nothing in the reminder flow may call a model."""
    calls = []

    def forbidden(*a, **k):
        calls.append((a, k))
        raise AssertionError("a reminder route called a model")

    monkeypatch.setattr(llm, "teacher_chat_model", forbidden)
    monkeypatch.setattr(llm, "ask_jev", forbidden)
    monkeypatch.setattr(judge_mod, "default_teacher", forbidden)
    monkeypatch.setattr(judge_mod, "default_stronger", forbidden)
    yield calls
    assert calls == []


def reminders():
    return importlib.import_module("src.memory.reminders").ReminderStore()


def email_mod():
    return importlib.import_module("src.server.email")


def someone():
    n = uuid4().hex[:10]
    return f"learner-{n}", f"zz{n}@example.com"


def subscribed():
    user, address = someone()
    store = reminders()
    assert store.confirm(store.save_email(user, address)) is True
    return user, address


def passed(user, piece=MS1, days_ago=20):
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    EvidenceStore().add_pass(user, piece, ["tool_definition"], at=at)


def due_at(user, piece=MS1):
    found = EvidenceStore().checkins(user, datetime.now(timezone.utc))
    return next(c.due_at for c in found if c.piece_id == piece)


def client():
    return TestClient(app_mod.app, raise_server_exceptions=False)


def post(path, payload=None, headers=None):
    ip = f"10.231.{next(_ip) % 250}.{next(_ip) % 250}"
    return client().post(path, json=payload, headers={"x-forwarded-for": ip, **(headers or {})})


def remind(token=TOKEN):
    return post("/ops/reminders", headers={} if token is None else {"X-Ops-Token": token})


def ran(sent, failed=0):
    r = remind()
    assert r.status_code == 200, r.text
    got = r.json()
    assert set(got) == {"sent", "failed", "skipped"}
    assert (got["sent"], got["failed"]) == (sent, failed)


def save(user, address):
    return post("/agent/reminders/email", {"user_id": user, "email": address})


# ---- the store ----------------------------------------------------------------

def test_a_saved_email_counts_only_after_it_is_confirmed():
    user, address = someone()
    store = reminders()
    key = store.save_email(user, address)
    assert store.confirmed() == []
    assert store.learner_for(key) == user
    assert store.confirm("not-a-key") is False and store.confirmed() == []
    assert store.confirm(key) is True
    assert reminders().confirmed() == [(user, address)]  # kept on disk


def test_the_store_lives_on_disk_under_the_data_folder(tmp_path):
    user, address = subscribed()
    path = tmp_path / "store" / "reminders.sqlite"
    assert path.is_file()
    mod = importlib.import_module("src.memory.reminders")
    assert mod.ReminderStore(path).confirmed() == [(user, address)]


def test_keys_are_long_random_url_safe_and_the_link_key_is_stable():
    (u1, a1), (u2, a2) = someone(), someone()
    store = reminders()
    k1, k2 = store.save_email(u1, a1), store.save_email(u2, a2)
    store.confirm(k1), store.confirm(k2)
    links = [store.link_key(u1), store.link_key(u2)]
    assert store.link_key(u1) == links[0] == reminders().link_key(u1)
    assert len({k1, k2, *links}) == 4
    for key in (k1, k2, *links):
        assert re.fullmatch(r"[A-Za-z0-9_-]{22,}", key), key  # 128 bits or more
    assert [store.learner_for(k) for k in links] == [u1, u2]
    assert store.learner_for("not-a-key") is None


def test_saving_again_replaces_the_address_and_turns_off_an_earlier_unsubscribe():
    user, first = subscribed()
    store = reminders()
    assert store.unsubscribe(store.link_key(user)) is True
    assert store.confirmed() == []
    _, second = someone()
    key = store.save_email(user, second)
    assert store.confirmed() == []  # the new address is not confirmed yet
    store.confirm(key)
    assert store.confirmed() == [(user, second)]
    assert store.unsubscribe("not-a-key") is False


def test_a_sent_mark_is_for_one_learner_piece_and_due_date():
    (u1, _), (u2, _) = subscribed(), subscribed()
    at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    store = reminders()
    assert store.was_sent(u1, MS1, at) is False
    store.mark_sent(u1, MS1, at)
    assert reminders().was_sent(u1, MS1, at) is True
    assert store.was_sent(u2, MS1, at) is False
    assert store.was_sent(u1, MS2, at) is False
    assert store.was_sent(u1, MS1, at + timedelta(days=14)) is False


# ---- the sender ---------------------------------------------------------------

def test_the_sender_uses_gmail_over_ssl_from_learn_faster(mail):
    email_mod().send_email("to231@example.com", "Subject 231", "Text 231")
    assert mail.connections == [("smtp.gmail.com", 465)]
    assert mail.logins == [(SENDER, PASSWORD)]
    ((to, msg),) = mail.sent
    assert to == ["to231@example.com"]
    assert msg["From"] == f"Learn Faster <{SENDER}>"
    assert msg["Subject"] == "Subject 231" and "Text 231" in body(msg)


def test_the_from_address_can_be_set(mail, monkeypatch):
    monkeypatch.setenv("REMINDER_FROM", "Tutor <hello@example.org>")
    email_mod().send_email("to231@example.com", "s", "t")
    assert mail.sent[0][1]["From"] == "Tutor <hello@example.org>"


@pytest.mark.parametrize("missing", ["SMTP_USER", "SMTP_APP_PASSWORD"])
def test_the_sender_says_it_is_not_set_up_without_its_user_or_password(mail, monkeypatch, missing):
    monkeypatch.delenv(missing)
    mod = email_mod()
    with pytest.raises(mod.EmailNotSetUp) as e:
        mod.send_email("secret231@example.com", "s", "t")
    assert "secret231" not in str(e.value)
    assert mail.sent == []


SMTP_ERRORS = {
    "refused": lambda a: smtplib.SMTPRecipientsRefused({a: (550, f"no such user {a}".encode())}),
    "login": lambda a: smtplib.SMTPAuthenticationError(535, f"bad login for {a}".encode()),
    "network": lambda a: OSError(f"network down while mailing {a}"),
    "timeout": lambda a: TimeoutError(f"timed out mailing {a}"),
}


@pytest.mark.parametrize("kind", SMTP_ERRORS)
def test_any_mail_error_is_email_failed_without_the_address(mail, kind):
    mail.fail = SMTP_ERRORS[kind]
    mod = email_mod()
    with pytest.raises(mod.EmailFailed) as e:
        mod.send_email("secret231@example.com", "s", "t")
    assert "secret231" not in str(e.value)


# ---- saving an email ----------------------------------------------------------

def test_saving_an_email_sends_a_confirm_link_and_never_echoes_the_address(mail):
    user, address = someone()
    r = save(user, address)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "sent"}
    ((to, msg),) = mail.sent
    assert to == [address]
    key = link_key(msg, "confirm")
    assert reminders().confirmed() == []
    got = post("/agent/reminders/confirm", {"key": key})
    assert got.status_code == 200 and got.json() == {"status": "confirmed"}
    assert reminders().confirmed() == [(user, address)]


def test_an_unconfirmed_address_gets_no_reminder(mail):
    user, address = someone()
    passed(user)
    assert save(user, address).status_code == 200
    mail.sent.clear()
    ran(sent=0)
    assert mail.sent == []


@pytest.mark.parametrize("bad", [
    "", "plain", "a@", "@example.com", "a@b", "a b@example.com",
    "a@example.com,b@example.com", "a@example.com\r\nBcc: b@example.com",
])
def test_a_badly_formed_email_is_refused_with_a_plain_message(mail, bad):
    user, _ = someone()
    r = save(user, bad)
    assert r.status_code == 400, r.text
    assert r.json() == {"detail": BAD_EMAIL}
    assert mail.sent == []
    store = reminders()
    assert store.confirmed() == []


def test_saving_without_the_email_service_says_not_set_up(mail, monkeypatch):
    monkeypatch.delenv("SMTP_APP_PASSWORD")
    r = save(*someone())
    assert r.status_code == 503 and r.json() == {"detail": NOT_SET_UP}
    assert mail.sent == []


def test_a_confirm_mail_that_cannot_be_sent_is_an_error_without_the_address(mail):
    mail.fail = SMTP_ERRORS["refused"]
    user, address = someone()
    r = save(user, address)
    assert r.status_code >= 400 and r.status_code not in (404, 405, 422), r.text
    assert isinstance(r.json()["detail"], str)
    assert address not in r.text


@pytest.mark.parametrize("path", ["confirm", "open", "unsubscribe"])
def test_an_unknown_key_is_404(path):
    subscribed()
    r = post(f"/agent/reminders/{path}", {"key": "A" * 32})
    assert r.status_code == 404
    assert r.json()["detail"] != "Not Found"  # the route exists and refused the key


# ---- the address stays private ------------------------------------------------

def test_a_saved_email_belongs_to_that_learner_only(mail):
    (u1, a1), (u2, a2) = subscribed(), subscribed()
    passed(u1, MS1)
    passed(u2, MS2)
    ran(sent=2)
    (m1,), (m2,) = mail.to(a1), mail.to(a2)
    assert TITLES[MS1] in body(m1) and TITLES[MS2] not in body(m1)
    assert TITLES[MS2] in body(m2) and TITLES[MS1] not in body(m2)
    for msg, user in ((m1, u1), (m2, u2)):
        got = post("/agent/reminders/open", {"key": link_key(msg, "checkin")})
        assert got.status_code == 200 and got.json() == {"user_id": user}


def test_the_address_is_on_disk_only_in_the_reminder_store_and_never_logged_or_traced(
        mail, tmp_path, caplog, capsys):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    logfire, langsmith = InMemorySpanExporter(), InMemorySpanExporter()
    caplog.set_level(logging.DEBUG)
    tracing.setup({"logfire": logfire, "langsmith": langsmith})
    try:
        user, address = someone()
        passed(user)
        assert save(user, address).status_code == 200
        post("/agent/reminders/confirm", {"key": link_key(mail.sent[0][1], "confirm")})
        ran(sent=1)
        passed(user, MS2)
        mail.fail = SMTP_ERRORS["refused"]
        ran(sent=0, failed=1)
        save(user, address)
        spans = logfire.get_finished_spans() + langsmith.get_finished_spans()
        traced = "\n".join(s.to_json() for s in spans)
    finally:
        tracing.setup({})
    name = address.split("@")[0]
    assert name not in traced
    assert name not in caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    out = capsys.readouterr()
    assert name not in out.out + out.err
    assert name not in str(events.EVENTS.recent())
    holding = [p.name for p in tmp_path.rglob("*") if p.is_file() and name.encode() in p.read_bytes()]
    assert holding and all(n.startswith("reminders.sqlite") for n in holding), holding


# ---- the daily send -----------------------------------------------------------

def test_one_email_per_due_check_in_and_a_second_run_sends_nothing(mail):
    user, address = subscribed()
    passed(user)
    due = due_at(user)
    ran(sent=1)
    assert len(mail.to(address)) == 1
    assert reminders().was_sent(user, MS1, due) is True
    ran(sent=0)
    assert len(mail.sent) == 1


def test_nothing_is_sent_before_the_check_in_is_due_or_without_an_email(mail):
    early, _ = subscribed()
    passed(early, days_ago=3)
    no_email, _ = someone()
    passed(no_email)
    ran(sent=0)
    assert mail.sent == []


def test_a_graded_check_in_is_not_emailed(mail):
    user, _ = subscribed()
    passed(user)
    EvidenceStore().add_checkin(user, MS1, ["tool_definition"], True)
    ran(sent=0)
    assert mail.sent == []


def test_one_email_lists_every_due_piece_and_a_later_piece_gets_its_own(mail):
    user, address = subscribed()
    passed(user, MS1)
    passed(user, MS2)
    assert remind().status_code == 200
    (msg,) = mail.to(address)
    assert TITLES[MS1] in body(msg) and TITLES[MS2] in body(msg)
    store = reminders()
    assert store.was_sent(user, MS1, due_at(user, MS1))
    assert store.was_sent(user, MS2, due_at(user, MS2))

    later, other = subscribed()
    passed(later, MS1)
    ran(sent=1)
    passed(later, MS2)
    mail.sent.clear()
    ran(sent=1)
    (second,) = mail.to(other)
    assert TITLES[MS2] in body(second) and TITLES[MS1] not in body(second)


def test_the_email_names_the_piece_links_to_the_check_in_and_holds_no_test_answer_or_score(mail):
    user, address = subscribed()
    passed(user)
    store = EvidenceStore()
    store.add_run(user, MS1, ["tool_definition"], 36, 37)
    store.save_question(user, SavedQuestion(
        piece_id=MS1, due_at=due_at(user), question="QUESTION_MARK_231"))
    ran(sent=1)
    (msg,) = mail.to(address)
    text = whole(msg)
    assert TITLES[MS1] in text
    assert link_key(msg, "checkin") == reminders().link_key(user) == link_key(msg, "stop")
    course = app_mod._course("support_bot")
    milestone = next(m for m in course.public_view()["milestones"] if m["id"] == MS1)
    for hidden in [*milestone["test_names"], milestone["starter_code"].strip(),
                   "QUESTION_MARK_231", "36/37", "36 of 37"]:
        assert hidden not in text, hidden


def test_after_one_unsubscribe_with_no_sign_in_no_more_email(mail, monkeypatch):
    user, _ = subscribed()
    passed(user, MS1)
    ran(sent=1)
    key = link_key(mail.sent[0][1], "stop")
    monkeypatch.setattr(guards, "DEMO_TOKEN", "demo-231")  # the live site's gate is on
    r = post("/agent/reminders/unsubscribe", {"key": key})
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "stopped"}
    assert post("/agent/reminders/unsubscribe", {"key": key}).status_code in (200, 404)  # twice is safe
    passed(user, MS2)
    mail.sent.clear()
    ran(sent=0)
    assert mail.sent == []


def test_a_failed_send_is_logged_not_marked_and_retried_next_run(mail, caplog):
    caplog.set_level(logging.WARNING)
    (u1, a1), (u2, a2) = subscribed(), subscribed()
    passed(u1)
    passed(u2)
    mail.fail = lambda to: SMTP_ERRORS["refused"](to) if a1 in to else None
    ran(sent=1, failed=1)  # one refusal does not stop the others
    assert len(mail.to(a2)) == 1 and mail.to(a1) == []
    assert reminders().was_sent(u1, MS1, due_at(u1)) is False
    logged = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    logged += [str(row) for row in events.EVENTS.recent()]
    assert re.search(r"remind|email|smtp|mail", "\n".join(logged), re.I), logged

    mail.fail = None
    ran(sent=1)
    assert len(mail.to(a1)) == 1 and len(mail.to(a2)) == 1


@pytest.mark.parametrize("token", [None, "", "wrong-token"])
def test_a_wrong_or_missing_ops_token_gets_401_and_sends_nothing(mail, token):
    user, _ = subscribed()
    passed(user)
    assert remind(token).status_code == 401
    assert mail.sent == []
    assert reminders().was_sent(user, MS1, due_at(user)) is False


def test_the_route_is_closed_when_no_ops_token_is_configured(mail, monkeypatch):
    user, _ = subscribed()
    passed(user)
    ran(sent=1)  # the route is there
    passed(user, MS2)
    mail.sent.clear()
    monkeypatch.delenv("OPS_CHECK_TOKEN")
    assert remind().status_code == 404
    assert mail.sent == []


def test_the_job_needs_the_ops_token_only_not_the_demo_token(mail, monkeypatch):
    monkeypatch.setattr(guards, "DEMO_TOKEN", "demo-231")
    user, _ = subscribed()
    passed(user)
    ran(sent=1)


@pytest.mark.parametrize("missing", ["SMTP_USER", "SMTP_APP_PASSWORD"])
def test_without_the_email_key_the_job_says_not_set_up_and_marks_nothing(
        mail, monkeypatch, missing):
    user, _ = subscribed()
    passed(user)
    monkeypatch.delenv(missing)
    r = remind()
    assert r.status_code == 503, r.text
    assert r.json() == {"detail": NOT_SET_UP}
    assert mail.sent == []
    assert reminders().was_sent(user, MS1, due_at(user)) is False
    monkeypatch.setenv(missing, "back-231")
    ran(sent=1)


def test_asking_for_confirm_mails_over_and_over_is_limited(mail):
    """Last in the file: it uses up whatever limit the route has."""
    user, address = someone()
    codes = []
    for _ in range(100):
        r = client().post("/agent/reminders/email", json={"user_id": user, "email": address},
                          headers={"x-forwarded-for": "10.231.251.251"})
        codes.append(r.status_code)
        if r.status_code != 200:
            break
    assert codes[-1] == 429, codes[-3:]
    assert address not in r.text
    assert len(mail.sent) == len(codes) - 1


# ---- the daily job ------------------------------------------------------------

def test_a_daily_workflow_calls_the_route_with_the_secret_token():
    found = []
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = path.read_text()
        called = text + "".join((ROOT / s).read_text() for s in re.findall(r"scripts/[\w.-]+", text)
                                if (ROOT / s).is_file())
        if "ops/reminders" in called:
            found.append(text)
    assert len(found) == 1, "no workflow calls POST /ops/reminders"
    (text,) = found
    crons = re.findall(r"cron:\s*[\"']([^\"']+)[\"']", text)
    assert len(crons) == 1
    assert re.fullmatch(r"\d{1,2} \d{1,2} \* \* \*", crons[0]), f"not once a day: {crons[0]}"
    assert "secrets.OPS_CHECK_TOKEN" in text
