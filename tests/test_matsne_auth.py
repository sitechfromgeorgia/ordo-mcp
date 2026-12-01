"""Offline tests for the optional signed-in (paid subscription) access to matsne.gov.ge and for
the "what changed in this act" flow (no network).

    uv run python tests/test_matsne_auth.py
    uv run --no-project --with pytest python -m pytest -q tests

Fixtures (tests/fixtures/matsne/):
  * sub_paywalled.html  - REAL signed-out page of Government Resolution №257 of 31/05/2019
    (doc 4578118, 32 versions / 31 amending acts), captured 2026-12-01 and reduced to its first two
    articles: matsne serves this ORIGINAL text for every ?publication=N, with the notice
    "დოკუმენტის კონსოლიდირებული ვარიანტის ნახვა ფასიანია".
  * login_form.html     - REAL signed-out /ka/user page (Drupal login form), scripts removed.
  * login_bad_credentials.html, login_success.html - SYNTHETIC: the real login page plus Drupal's
    standard error box / with the form replaced and <body class="… logged-in …">.
  * the signed-in (consolidated) views of doc 4578118 are derived from sub_paywalled.html in
    `consolidated()` below - also synthetic (the added article text is invented).
  The markers these synthetic pages rely on were confirmed on 2026-12-01 in a browser session the
  account owner signed in to: <body class="… logged-in …"> on every page, /ka/user without the login
  form, the notice block reading "კონსოლიდირებული ვერსია (საბოლოო)", the requested publication marked
  active, tree URL …/tree/{id}/{publication}.  Not captured: the page Drupal answers a WRONG password
  with, and the notice shown to an account that has no right to an act.
"""

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import matsne_api  # noqa: E402
from matsne_api import MATSNE_PASS_ENV, MATSNE_USER_ENV, MatsneAPI  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "matsne"
DOC, CIVIL, AMENDING = 4578118, 31702, 7036991  # 7036991 = the act behind version 31 of DOC
USER, PASS = "fixture-user", "fixture-P@ss w0rd&1"
MARK = "<!--fixture: articles 3-70 removed-->"


def fx(name: str) -> str:
    return (FIX / name).read_text(encoding="utf-8")


PAYWALLED, LOGIN_FORM, LOGIN_BAD, LOGIN_OK = (fx(n) for n in (
    "sub_paywalled.html", "login_form.html", "login_bad_credentials.html", "login_success.html"))
DENIED = fx("access_denied.html")

V30 = ('<p class="abzacixml">3. ნებართვის გამცემი ორგანო განცხადებას განიხილავს ელექტრონული ფორმით '
       '(სატესტო ჩანართი, ვერსია 30).</p>\n'
       '<p class="abzacixml">საქართველოს მთავრობის 2026 წლის 1 ოქტომბრის დადგენილება №401 – ვებგვერდი, '
       '02.10.2026წ.</p>\n')
V31 = (V30.replace("ვერსია 30).</p>\n", "ვერსია 30).</p>\n<p class=\"abzacixml\">4. ელექტრონული განცხადების "
                   "ფორმას ამტკიცებს სამინისტრო (სატესტო ჩანართი, ვერსია 31).</p>\n", 1)
       + '<p class="abzacixml">საქართველოს მთავრობის 2026 წლის 2 ნოემბრის დადგენილება №455 – ვებგვერდი, '
         '03.11.2026წ.</p>\n')


def consolidated(pub: int) -> str:
    """SYNTHETIC signed-in page of DOC at version `pub` (31 = current): the paywalled page without
    the paid-access notice, <body class="logged-in">, the version marked active, extra text in art. 2."""
    h = PAYWALLED.replace("not-logged-in", "logged-in", 1)
    h = re.sub(r'<div class="alert alert-info">.*?</div>', '', h, count=1, flags=re.S)
    # the hint texts below are matsne's real ones for a signed-in visitor (seen 2026-12-01)
    hint = "კონსოლიდირებული ვერსია (საბოლოო)" if pub == 31 else (
        "ყურადღება! ვერსია, რომელსაც ამჟამად ეცნობით, არ წარმოადგენს დოკუმენტის ბოლო რედაქციას. დოკუმენტის ბოლო "
        "რედაქციის გასაცნობად აირჩიეთ შესაბამისი კონსოლიდირებული ვერსია. კონსოლიდირებული ვერსია (01/10/2026 - 02/11/2026)")
    h, n = re.subn(r'პირველადი სახე \([^)]*\)', hint, h, count=1)
    assert n == 1
    h = h.replace('class="active list-group-item">', 'class=" list-group-item">')
    h, n = re.subn(r'(publication=%d"\s*class=")( list-group-item">)' % pub, r'\1active\2', h)
    assert n == 1 and MARK in h
    h = h.replace(f"tree\\/{DOC}\\/0", f"tree\\/{DOC}\\/{pub}")
    return h.replace(MARK, {31: V31, 30: V30}.get(pub, "") + MARK, 1)


class Site(MatsneAPI):
    """MatsneAPI in front of a fake matsne: page fetches and the login POST come from fixtures."""

    def __init__(self, accepts=(USER, PASS), **kw):
        kw.setdefault("rate_limit", 0)
        super().__init__(**kw)
        self.accepts = accepts
        self.signed_in = False       # server-side session state
        self.posts = []              # every login form submission (field dicts)
        self.gets = []
        self.login_page = LOGIN_FORM
        self.post_answer = None      # override the answer of the login POST
        self.extra = {(CIVIL, None): fx("civil_v140.html"), (CIVIL, 140): fx("civil_v140.html"),
                      (CIVIL, 138): fx("civil_v138.html"), (AMENDING, None): fx("amending_act.html")}

    def _request(self, url, method="GET", data=None, accept_json=False, retries=2):
        path = url[len(self.BASE):]
        self.gets.append(path)
        if path == "/ka/user":
            return LOGIN_OK if self.signed_in else self.login_page
        m = re.fullmatch(r'/(?:ka|en)/document/view/(\d+)(?:\?publication=(\d+))?', path)
        if not m:
            return DENIED
        doc, pub = int(m.group(1)), int(m.group(2)) if m.group(2) else None
        if doc == DOC:
            return consolidated(31 if pub is None else pub) if self.signed_in else PAYWALLED
        return self.extra.get((doc, pub), DENIED)

    def _login_post(self, url, fields):
        self.posts.append(dict(fields))
        assert url == "https://matsne.gov.ge/ka/user"
        if self.post_answer is not None:
            return self.post_answer
        if (fields.get("name"), fields.get("pass")) == self.accepts:
            self.signed_in = True
            self._cookies["SSESS0123456789abcdef0123456789abcdef"] = "session-token"
            return LOGIN_OK
        self._cookies["SSESS0123456789abcdef0123456789abcdef"] = "anonymous-messages"  # Drupal does this
        return LOGIN_BAD


def no_env(monkeypatch):
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, "")
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, "")


def no_secrets(*objects):
    blob = json.dumps(objects, ensure_ascii=False, default=repr)
    assert USER not in blob and PASS not in blob and "session-token" not in blob, "a secret leaked into an output"


# ── anonymous: unchanged behaviour, but the paywall is no longer silent ───────

def test_anonymous_never_logs_in_and_flags_the_paywall(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    doc = api.get_document(DOC, include_tree=False, include_comments=False, include_back_references=False)
    assert doc["authenticated"] is False and doc["paywalled"] is True and doc["text_version"] == "original"
    assert "ფასიანია" in doc["matsne_notice"] and MATSNE_USER_ENV in doc["access_warning"]
    assert "ORIGINAL" in doc["access_warning"] and doc["text"]          # the text is still returned
    assert api.posts == [] and "/ka/user" not in api.gets                # no login without credentials
    art = api.get_article("2", doc_id=DOC, publication=31)               # matsne answers publication 0
    assert art["publication"] == 0 and art["paywalled"] is True and "ვერსია 31" not in art["text"]
    versions = api.list_versions(DOC)
    assert len(versions["versions"]) == 32 and len(versions["amendments"]) == 31 and versions["paywalled"] is True
    status = api.account_status()
    assert status == {**status, "configured": False, "authenticated": False, "state": "anonymous"}
    assert "how_to_enable" in status and status["environment_variables"] == [MATSNE_USER_ENV, MATSNE_PASS_ENV]
    assert api.account_status(check=True)["authenticated"] is False and api.posts == []


def test_anonymous_law_is_not_paywalled(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    art = api.get_article("1145", doc_id=CIVIL)
    assert art["authenticated"] is False and "paywalled" not in art and "access_warning" not in art
    assert "paywalled" not in api.list_versions(CIVIL) and api.posts == []


def test_compare_versions_refuses_a_paywalled_act_instead_of_reporting_no_change(monkeypatch):
    no_env(monkeypatch)
    res = Site().compare_versions(DOC, 30, 31)
    assert res["error_code"] == "paywalled" and res["paywalled"] is True and "matsne_law_changes" in res["error"]
    assert "modified" not in res


# ── login ─────────────────────────────────────────────────────────

def test_login_is_lazy_and_happens_once():
    api = Site(username=USER, password=PASS)
    assert api.auth_configured() and not api.authenticated
    assert "paywalled" not in api.get_article("1145", doc_id=CIVIL) and api.posts == []  # a free law: no login
    text = api.get_full_text(DOC)
    assert len(api.posts) == 1 and api.authenticated
    sent = api.posts[0]
    assert sent["name"] == USER and sent["pass"] == PASS and sent["form_id"] == "user_login"
    assert sent["form_build_id"].startswith("form-") and sent["op"] == "შესვლა"
    assert text["authenticated"] is True and "paywalled" not in text and "ვერსია 31" in text["text"]
    art = api.get_article("2", doc_id=DOC, publication=30)
    assert art["publication"] == 30 and "ვერსია 30" in art["text"] and "ვერსია 31" not in art["text"]
    assert len(api.posts) == 1                                           # the session is reused
    status = api.account_status()
    assert status["authenticated"] and status["state"] == "ok" and status["logged_in_at"].endswith("+00:00")
    no_secrets(status, text, art, repr(api), str(api))


def test_credentials_come_from_the_environment_at_login_time(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    assert not api.auth_configured()
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, USER)
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, PASS)
    state = repr({k: v for k, v in vars(api).items() if k not in ("extra", "login_page", "accepts")})
    assert api.auth_configured() and USER not in state and PASS not in state  # not copied onto the object
    status = api.account_status(check=True)
    assert status["authenticated"] and len(api.posts) == 1
    no_secrets(status)


def test_bad_credentials_are_reported_once_and_never_retried():
    api = Site(username=USER, password="wrong-" + PASS)
    first = api.get_full_text(DOC)
    for _ in range(3):
        api.get_full_text(DOC)
        api.account_status(check=True)
    assert len(api.posts) == 1, "a rejected login must never be submitted again (account lock-out)"
    assert first["authenticated"] is False and first["paywalled"] is True
    assert first["login_error"]["error_code"] == "bad_credentials"
    status = api.account_status()
    assert status["state"] == "failed" and status["error_code"] == "bad_credentials"
    assert "unrecognized username or password" in status["error"]
    blob = json.dumps([first, status], ensure_ascii=False)
    assert "wrong-" not in blob and PASS not in blob and USER not in blob


def test_captcha_on_the_login_form_is_an_error_not_a_workaround():
    api = Site(username=USER, password=PASS)
    api.login_page = LOGIN_FORM.replace('<input type="hidden" name="form_id"',
                                        '<div class="g-recaptcha" data-sitekey="x"></div>\n'
                                        '<input type="hidden" name="form_id"', 1)
    assert api.login_page != LOGIN_FORM
    status = api.account_status(check=True)
    assert status["error_code"] == "captcha_required" and api.posts == []
    api.get_full_text(DOC)
    assert api.posts == []                                               # fatal: nothing is ever submitted


def test_blocked_account_is_fatal():
    api = Site(username=USER, password=PASS)
    api.post_answer = LOGIN_BAD.replace(
        "Sorry, unrecognized username or password.",
        "Sorry, there have been more than 5 failed login attempts for this account. It is temporarily blocked.")
    assert api.account_status(check=True)["error_code"] == "account_blocked"
    api.get_full_text(DOC)
    assert len(api.posts) == 1


def test_unconfirmed_login_explains_itself_without_secrets():
    """Seen live 2026-12-01: the form was accepted for sending but the answer was a signed-out page
    without the login form (the account was signed in in a browser at the time)."""
    api = Site(username=USER, password=PASS)
    api.post_answer = PAYWALLED                                          # signed-out page, no login form
    status = api.account_status(check=True)
    assert status["error_code"] == "login_unconfirmed" and "signed in somewhere else" in status["error"]
    assert "signed-out visitor" in status["error"] and "login form on the page: no" in status["error"]
    assert "session cookie received: no" in status["error"]
    api.get_full_text(DOC)
    assert len(api.posts) == 1                                           # fatal until restart
    no_secrets(status)
    limited = Site(username=USER, password=PASS)                         # SYNTHETIC wording of a session-limit refusal
    limited.post_answer = PAYWALLED.replace('<div class="alert alert-info">', '<div class="alert alert-warning">'
                                            'The maximum number of simultaneous sessions for your account has been '
                                            'reached.</div>\n<div class="alert alert-info">', 1)
    status = limited.account_status(check=True)
    assert status["error_code"] == "session_limit" and "simultaneous sessions" in status["error"]
    limited.post_answer = None
    limited._auth["last_attempt"] -= limited.LOGIN_RETRY_COOLDOWN + 1
    assert limited.get_full_text(DOC)["authenticated"] is True          # not fatal: works once the other session is gone


def test_only_one_variable_set_is_misconfigured(monkeypatch):
    no_env(monkeypatch)
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, USER)
    api = Site()
    status = api.account_status(check=True)
    assert status["configured"] is False and status["error_code"] == "misconfigured"
    assert api.get_full_text(DOC)["paywalled"] is True and api.posts == []
    no_secrets(status)


def test_network_error_is_retried_later_but_only_twice():
    api = Site(username=USER, password=PASS)
    api.post_answer = f"ERROR: URLError: <urlopen error timed out> {PASS}"   # worst case: echoes a secret
    status = api.account_status(check=True)
    assert status["error_code"] == "network_error" and len(api.posts) == 1
    no_secrets(status)
    api.get_full_text(DOC)
    assert len(api.posts) == 1                                           # cooldown
    api._auth["last_attempt"] -= api.LOGIN_RETRY_COOLDOWN + 1
    api.get_full_text(DOC)
    assert len(api.posts) == 2
    api._auth["last_attempt"] -= api.LOGIN_RETRY_COOLDOWN + 1
    api.get_full_text(DOC)
    assert len(api.posts) == 2 == api.LOGIN_MAX_FAILURES                 # gave up
    api2 = Site(username=USER, password=PASS)                            # ... and a later success clears it
    api2.post_answer = "ERROR: URLError"
    api2.account_status(check=True)
    api2.post_answer = None
    api2._auth["last_attempt"] -= api2.LOGIN_RETRY_COOLDOWN + 1
    assert api2.get_full_text(DOC)["authenticated"] is True and api2._auth["failures"] == 0


def test_expired_session_is_renewed_once():
    api = Site(username=USER, password=PASS)
    assert api.get_full_text(DOC)["authenticated"] is True
    api.signed_in = False                                                # the server dropped the session
    soon = api.get_full_text(DOC)                                        # right after a login: no second submission
    assert len(api.posts) == 1 and soon["authenticated"] is False and soon["paywalled"] is True
    assert api.account_status()["state"] == "expired"
    api._auth["logged_in_at"] -= api.RELOGIN_MIN_INTERVAL + 1
    again = api.get_full_text(DOC)
    assert len(api.posts) == 2 and again["authenticated"] is True and "ვერსია 31" in again["text"]
    assert api.account_status()["state"] == "ok"


def test_signed_in_without_a_right_to_the_act_says_so():
    class NoSubscription(Site):
        def _request(self, url, **kw):
            page = super()._request(url, **kw)
            # signed in, but matsne still shows the original text with its paid notice
            return PAYWALLED.replace("not-logged-in", "logged-in", 1) if f"/view/{DOC}" in url and self.signed_in else page
    api = NoSubscription(username=USER, password=PASS)
    doc = api.get_full_text(DOC)
    assert doc["authenticated"] is True and doc["paywalled"] is True and len(api.posts) == 1
    assert "IS signed in" in doc["access_warning"] and MATSNE_USER_ENV not in doc["access_warning"]
    api.get_full_text(DOC)
    assert len(api.posts) == 1


def test_page_session_and_scrub_helpers():
    f = MatsneAPI._page_session
    assert f(PAYWALLED) == "out" and f(LOGIN_FORM) == "out" and f(LOGIN_OK) == "in" and f(consolidated(31)) == "in"
    assert f(DENIED) == "" and f('{"html": "x"}') == "" and f(None) == ""
    assert MatsneAPI._paywall(PAYWALLED) and not MatsneAPI._paywall(consolidated(31)) \
        and not MatsneAPI._paywall(fx("civil_v140.html"))
    s = MatsneAPI._scrub("a fixture-P%40ss+w0rd%261 b fixture-P@ss w0rd&amp;1 c " + PASS, PASS)
    assert "w0rd" not in s and s.count("***") == 3


def test_login_post_refuses_to_follow_a_redirect_to_another_host():
    src = Path(matsne_api.__file__).read_text(encoding="utf-8")
    body = src[src.index("def _login_post"):src.index("def _login_message")]
    assert "target.hostname != host" in body and "return None" in body and "retries" not in body.split('"""')[2]


# ── "what changed" ────────────────────────────────────────────────

def test_changes_anonymous_law_gives_article_diff_and_consolidated_text(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    res = api.changes(CIVIL)                                             # default: the latest amendment
    assert res["mode"] == "article_diff" and res["authenticated"] is False and "paywalled" not in res
    assert res["from"]["publication"] == 138 and res["to"]["publication"] == 140 and res["to"]["is_current"]
    assert res["modified"] == ["1145"] and res["added"] == ["580^1"] and res["removed"] == []
    assert [a["publication"] for a in res["amending_acts"]] == [139, 140] and res["amending_acts_count"] == 2
    new = res["articles"][0]
    assert new["article"] == "580^1" and new["change"] == "added" and new["text"] and "diff" not in new
    entry = res["articles"][1]
    assert entry["article"] == "1145" and entry["change"] == "modified" and entry["lines_added"] >= 1
    assert "2¹." in entry["text"] and "+2¹." in entry["diff"] and "publication=140#part_" in entry["url"]
    assert "adoption" in res["caveat"].lower() and "1 article(s) modified" in res["summary"]
    assert api.posts == []


def test_changes_anonymous_paywalled_act_returns_the_amending_acts_text(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    res = api.changes(DOC)
    assert res["mode"] == "amending_acts_only" and res["consolidated_text_available"] is False
    assert res["paywalled"] is True and res["authenticated"] is False and "ORIGINAL" in res["access_warning"]
    assert res["from"]["publication"] == 30 and res["to"]["publication"] == 31
    assert [a["amending_doc_id"] for a in res["amending_acts"]] == [AMENDING]
    assert res["amending_acts"][0]["text"] and res["amending_act_texts_shown"] == 1
    assert "articles" not in res and "modified" not in res               # no invented diff
    wide = api.changes(DOC, from_date="01/01/2026", max_amending_acts=2, max_chars=200)
    assert wide["amending_acts_count"] > 2 and wide["amending_act_texts_shown"] == 2
    assert wide["amending_act_texts_omitted"] == wide["amending_acts_count"] - 2
    newest = wide["amending_acts"][-1]
    assert newest["publication"] == 31 and len(newest["text"]) <= 200 and newest["text_truncated"] is True
    assert "text" not in wide["amending_acts"][0]


def test_changes_signed_in_gives_the_consolidated_diff_of_a_paid_act():
    api = Site(username=USER, password=PASS)
    res = api.changes(DOC)
    assert res["authenticated"] is True and res["mode"] == "article_diff" and "paywalled" not in res
    assert res["modified"] == ["2"] and len(api.posts) == 1
    entry = res["articles"][0]
    assert "ვერსია 31" in entry["text"] and "ვერსია 30" in entry["text"]
    assert any("№455" in n for n in entry["amended_by"]) and not any("№401" in n for n in entry["amended_by"])
    assert "+4. ელექტრონული განცხადების" in entry["diff"]
    no_secrets(res)


def test_changes_version_selection_and_input_errors(monkeypatch):
    no_env(monkeypatch)
    api = Site()
    same = api.changes(CIVIL, from_date="2026-07-01", to_date="2026-08-01")
    assert same["mode"] == "no_change" and same["amending_acts"] == []
    early = api.changes(CIVIL, from_date="01/01/1990")
    assert early["from"]["publication"] == 138 and "precedes the first version" in early["notes"][0]
    assert api.changes(CIVIL, from_publication=138, to_publication=140)["modified"] == ["1145"]
    one = api.changes(CIVIL, article="1145")
    assert one["modified"] == ["1145"] and one["articles_shown"] == 1
    assert "not found" in api.changes(CIVIL, article="9999")["error"]
    assert "Unrecognized from_date" in api.changes(CIVIL, from_date="yesterday")["error"]
    assert "is not a version" in api.changes(CIVIL, from_publication=7)["error"]
    assert "newer than" in api.changes(CIVIL, from_publication=140, to_publication=138)["error"]
    assert "max_chars" in api.changes(CIVIL, max_chars=-1)["error"]
    assert api.changes(AMENDING)["mode"] == "no_versions"
    assert "error" in api.changes(999)                                   # Access Denied page -> error, not "no change"
    capped = api.changes(CIVIL, max_chars=120, max_articles=1)
    assert capped["articles"][0]["text_truncated"] is True and len(capped["articles"][0]["text"]) <= 120
    assert capped["added"] == ["580^1"] and capped["modified"] == ["1145"]      # key lists stay complete
    assert capped["articles_shown"] == 1 and capped["articles_omitted"] == 1 and capped["truncated"] is True


def test_mcp_tools_for_account_and_changes_exist(monkeypatch):
    import asyncio
    import mcp_server
    names = {t.name for t in asyncio.run(mcp_server.app.list_tools())}
    assert {"matsne_law_changes", "matsne_account_status"} <= names
    no_env(monkeypatch)
    site = Site()
    monkeypatch.setattr(mcp_server, "matsne", site)
    status = mcp_server.matsne_account_status()
    assert status["authenticated"] is False and status["configured"] is False
    assert mcp_server.matsne_law_changes(doc_id=DOC)["mode"] == "amending_acts_only"


if __name__ == "__main__":
    from _harness import run
    run(globals())
