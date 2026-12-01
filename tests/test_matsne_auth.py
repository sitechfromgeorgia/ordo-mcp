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

import email.message
import io
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import matsne_api  # noqa: E402
from matsne_api import MATSNE_PASS_ENV, MATSNE_USER_ENV, STATE_DIR_ENV, MatsneAPI  # noqa: E402

if __name__ == "__main__":  # plain-script run: never touch the user's real saved session (pytest: conftest.py)
    os.environ[STATE_DIR_ENV] = tempfile.mkdtemp(prefix="ordo-state-")
    os.environ["ORDO_CREDENTIAL_STORE"] = "off"  # never the real Windows Credential Manager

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


SESS = "SSESS0123456789abcdef0123456789abcdef"


class World:
    """Server-side state of the fake matsne, shared by several clients (the `--login` process and the
    MCP server process): the session tokens it currently accepts."""

    def __init__(self):
        self.sessions = set()
        self.issued = 0


class Site(MatsneAPI):
    """MatsneAPI in front of a fake matsne: page fetches and the login POST come from fixtures.
    A request is signed in when its session cookie is a token the (shared) World accepts."""

    def __init__(self, accepts=(USER, PASS), world=None, **kw):
        kw.setdefault("rate_limit", 0)
        super().__init__(**kw)
        self.accepts = accepts
        self.world = world or World()
        self.posts = []              # every login form submission (field dicts)
        self.gets = []
        self.login_page = LOGIN_FORM
        self.post_answer = None      # override the answer of the login POST
        self.extra = {(CIVIL, None): fx("civil_v140.html"), (CIVIL, 140): fx("civil_v140.html"),
                      (CIVIL, 138): fx("civil_v138.html"), (AMENDING, None): fx("amending_act.html")}

    @property
    def signed_in(self):
        return self._cookies.get(SESS) in self.world.sessions

    @signed_in.setter
    def signed_in(self, value):
        if not value:
            self.world.sessions.clear()  # the server dropped every session

    def _request(self, url, method="GET", data=None, accept_json=False, retries=2):
        path = url[len(self.BASE):]
        self.gets.append(path)
        if path == "/ka/user/logout":
            self.world.sessions.discard(self._cookies.get(SESS))
            return self.login_page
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
            self.world.issued += 1
            token = f"session-token-{self.world.issued}"
            self.world.sessions.add(token)
            self._cookies[SESS] = token
            return LOGIN_OK
        self._cookies[SESS] = "anonymous-messages"  # Drupal does this
        return LOGIN_BAD


def fresh_state(monkeypatch):
    """An empty saved-session directory of its own (also for plain-script runs, where no conftest
    isolates the tests from each other)."""
    monkeypatch.setitem(os.environ, "ORDO_CREDENTIAL_STORE", "off")
    monkeypatch.setitem(os.environ, STATE_DIR_ENV, tempfile.mkdtemp(prefix="ordo-state-"))


def no_env(monkeypatch):
    fresh_state(monkeypatch)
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


# ── the real _login_post against a fake network (redirects, cookies, trace) ──

def _msg(*headers):
    m = email.message.Message()
    for k, v in headers:
        m[k] = v
    return m


class _Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self._body = status, _msg(*headers), body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


class Opener:
    """Stands in for the urllib opener of `_login_post`: answers in order; 3xx / 4xx / 5xx raise
    HTTPError exactly like an opener that does not follow redirects."""

    def __init__(self, answers):
        self.answers, self.requests = list(answers), []

    def open(self, req, timeout=None):
        self.requests.append({"method": req.get_method(), "url": req.full_url, "data": req.data,
                              "cookie": req.get_header("Cookie") or ""})
        status, headers, body = self.answers.pop(0)
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "x", _msg(*headers), io.BytesIO(body.encode()))
        return _Resp(status, headers, body)


class RealPost(Site):
    """Site whose login POST runs the REAL MatsneAPI._login_post over a scripted Opener."""
    _login_post = MatsneAPI._login_post

    def __init__(self, answers=(), **kw):
        super().__init__(**kw)
        self.opener = Opener(answers)

    def _login_opener(self):
        return self.opener


OLD = "SESSfedcba9876543210fedcba98765432"
FUTURE = "Wed, 01-Jan-2048 00:00:00 GMT"


def test_login_post_carries_the_302_session_cookie_and_records_the_chain():
    api = RealPost([(302, [("Set-Cookie", f"{OLD}=deleted; expires=Thu, 01-Jan-1970 00:00:01 GMT; Max-Age=0; path=/"),
                           ("Set-Cookie", f"{SESS}=tok-1; expires={FUTURE}; path=/; secure; HttpOnly"),
                           ("Location", "https://matsne.gov.ge/ka/user/4242")], ""),
                    (200, [], LOGIN_OK)])
    api._cookies.update({OLD: "anonymous-old", "TS01a2b3c4": "fw"})
    page = api._login_post("https://matsne.gov.ge/ka/user", {"name": USER, "pass": PASS})
    assert page == LOGIN_OK
    post, get = api.opener.requests
    assert post["method"] == "POST" and b"fixture-user" in post["data"] and "anonymous-old" in post["cookie"]
    assert get["method"] == "GET" and get["data"] is None and get["url"].endswith("/ka/user/4242")
    assert f"{SESS}=tok-1" in get["cookie"] and OLD not in get["cookie"] and "deleted" not in get["cookie"]
    assert OLD not in api._cookies and api._cookies[SESS] == "tok-1" and api._cookie_expires[SESS] > time.time()
    assert api._login_trace == [
        {"method": "POST", "path": "/ka/user", "status": 302, "cookies_set": [OLD, SESS], "location": "/ka/user/N"},
        {"method": "GET", "path": "/ka/user/N", "status": 200, "cookies_set": []}]


def test_login_post_posts_once_and_refuses_redirects_off_matsne():
    for location in ("https://evil.example/ka/user", "http://matsne.gov.ge/ka/user"):
        api = RealPost([(302, [("Set-Cookie", f"{SESS}=tok"), ("Location", location)], "")])
        page = api._login_post("https://matsne.gov.ge/ka/user", {"name": USER, "pass": PASS})
        assert page.startswith("ERROR: RedirectRefused") and len(api.opener.requests) == 1
        assert api._login_trace[0]["refused"] is True and "evil" not in json.dumps(api._login_trace)
    api = RealPost([(307, [("Location", "/ka/user")], ""), (307, [("Location", "/ka/user")], ""), (200, [], LOGIN_FORM)])
    assert api._login_post("https://matsne.gov.ge/ka/user", {"name": USER, "pass": PASS}) == LOGIN_FORM
    assert [r["method"] for r in api.opener.requests] == ["POST", "GET", "GET"]   # the form is never re-posted
    loop = RealPost([(302, [("Location", "/ka/user/1")], "")] * 10)
    assert loop._login_post("https://matsne.gov.ge/ka/user", {}).startswith("ERROR: TooManyRedirects")
    assert len(loop.opener.requests) == loop.LOGIN_MAX_REDIRECTS + 1


def test_cookie_jar_honours_deletion_and_expiry():
    api = MatsneAPI()
    api._cookies.update(a="1", b="2", c="3")
    names = api._store_cookies(_msg(("Set-Cookie", "a=; path=/"), ("Set-Cookie", "b=x; Max-Age=0"),
                                    ("Set-Cookie", "c=deleted; expires=Thu, 01 Jan 1970 00:00:01 GMT"),
                                    ("Set-Cookie", "d=v=1; Max-Age=60")))
    assert names == ["a", "b", "c", "d"] and api._cookies == {"d": "v=1"} and api._cookie_expires["d"] > time.time()


# ── `--login` diagnostics ───────────────────────────────────────────────

def test_failed_login_prints_the_diagnostic_facts_and_no_secrets(monkeypatch):
    fresh_state(monkeypatch)
    final = PAYWALLED.replace('<div class="alert alert-info">',
                              f'<div class="messages error">Hello {USER}, something odd.</div>\n'
                              '<div class="alert alert-info">', 1)
    answers = [(302, [("Set-Cookie", "TS01a2b3c4=tsval-secret-1; path=/"),
                      ("Location", "https://matsne.gov.ge/ka/user/4242?destination=node/5")], ""),
               (403, [("Set-Cookie", "TS01a2b3c4=tsval-secret-2; path=/")], final)]
    lines, made = [], []

    def make_api(**kw):
        made.append(RealPost(answers, **kw))
        return made[-1]
    rc = matsne_api._cli_login(make_api=make_api, ask=lambda _: USER, ask_secret=lambda _: PASS, out=lines.append)
    text = "\n".join(lines)
    assert rc == 1 and "FAILED" in text and "login_unconfirmed" in text
    assert "step 1: POST /ka/user -> 302 location=/ka/user/N?destination=… cookies_set=['TS01a2b3c4']" in text
    assert "step 2: GET /ka/user/N?destination=… -> 403" in text
    assert "session_cookie_received: False" in text and "final_page_state: signed-out" in text
    assert "login_form_present: False" in text and "final_status: 403" in text
    assert "site_message: Hello ***, something odd." in text and "withheld" in text  # profile-page title
    assert "cookies_before_post: []" in text
    for secret in (USER, PASS, "4242", "tsval-secret", "node/5"):
        assert secret not in text, secret
    assert not os.path.exists(matsne_api.session_file_path())           # nothing saved
    assert made[0]._password == "" and len(made[0].opener.requests) == 2
    diag = made[0].login_diagnostics()
    assert diag["redirect_chain"][0]["status"] == 302 and diag["session_cookie_held"] is False


def _front_page():
    """SYNTHETIC home page /ka: a signed-in page WITHOUT the <body> state class (seen live 2026-12-01)."""
    page = re.sub(r'(<body\b[^>]*class="[^"]*?)\blogged-in\b', r'\1', LOGIN_OK, count=1)
    assert MatsneAPI._page_session(page) == "" and "<body" in page
    return page


def live_trace(world, token="tok-live"):
    """The answers of the live login of 2026-12-01 (cookie names as printed by --login; values invented)."""
    world.sessions.add(token)
    return [(302, [("Set-Cookie", "XZCookie=x1; path=/"), ("Set-Cookie", f"{SESS}=tok-first; path=/; secure"),
                   ("Set-Cookie", "Drupal.visitor.login_history=h; path=/"), ("Set-Cookie", "TS0163b0d2=t1; path=/"),
                   ("Location", "https://matsne.gov.ge/ka")], ""),
            (200, [("Set-Cookie", f"{SESS}={token}; path=/; secure"), ("Set-Cookie", "fav_notification=1; path=/")],
             _front_page())]


def test_login_redirecting_to_the_home_page_is_confirmed_with_one_get(monkeypatch):
    """Live 2026-12-01: POST /ka/user -> 302 /ka (session cookie set) -> 200 home page without a body
    state class.  That was reported as login_unconfirmed; it is a successful login."""
    no_env(monkeypatch)
    world = World()
    lines, made = [], []

    def make_api(**kw):
        made.append(RealPost(live_trace(world), world=world, **kw))
        return made[-1]
    rc = matsne_api._cli_login(make_api=make_api, ask=lambda _: USER, ask_secret=lambda _: PASS, out=lines.append)
    text = "\n".join(lines)
    assert rc == 0 and "RESULT: OK" in text and "consolidated text served" in text, text
    api = made[0]
    assert len(api.opener.requests) == 2 and api.opener.requests[0]["method"] == "POST"  # one POST
    assert api.login_diagnostics()["confirm_probe"] == {"path": "/ka/user", "signed_in": True,
                                                       "page_state": "signed-in", "login_form_present": False}
    data = json.loads(Path(matsne_api.session_file_path()).read_text(encoding="utf-8"))
    assert data["cookies"] == {SESS: "tok-live"}                         # only the session cookie
    server = Site(world=world)
    assert server.get_full_text(DOC)["authenticated"] is True and server.posts == []
    # the same redirect, but /ka/user still shows the login form -> really not signed in
    world2 = World()
    api2 = RealPost(live_trace(world2), world=world2, username=USER, password=PASS)
    world2.sessions.clear()
    assert api2.account_status(check=True)["error_code"] == "login_unconfirmed"
    assert api2.login_diagnostics()["confirm_probe"]["login_form_present"] is True and len(api2.opener.requests) == 2


def test_saved_session_check_accepts_a_user_page_without_the_body_class(monkeypatch):
    no_env(monkeypatch)
    world = World()
    assert _login(world)[0] == 0

    class NoBodyClass(Site):
        def _request(self, url, **kw):
            page = super()._request(url, **kw)
            return _front_page() if url.endswith("/ka/user") and page == LOGIN_OK else page
    server = NoBodyClass(world=world)
    assert server.get_full_text(DOC)["authenticated"] is True
    world.sessions.clear()
    server2 = NoBodyClass(world=world)                                   # signed out: the form is back
    assert server2.get_full_text(DOC)["login_error"]["error_code"] == "saved_session_expired"


# ── the sign-in WINDOW (`--login-gui`, MCP tool matsne_login_window) ──────────

class FakeProc:
    def __init__(self, exit_code=None):
        self.exit_code = exit_code

    def poll(self):
        return self.exit_code

    def wait(self, timeout=None):
        if self.exit_code is None:
            import subprocess
            raise subprocess.TimeoutExpired("x", timeout)
        return self.exit_code


def test_login_window_text_comes_from_the_same_login_and_has_no_secrets(monkeypatch):
    no_env(monkeypatch)
    world = World()
    rc, text = matsne_api._login_attempt_text(USER, PASS, make_api=lambda **kw: Site(world=world, **kw))
    assert rc == 0 and text.startswith("RESULT: OK") and USER not in text and PASS not in text
    assert json.loads(Path(matsne_api.session_file_path()).read_text(encoding="utf-8"))["cookies"] == {SESS: "session-token-1"}
    assert Site(world=world).get_full_text(DOC)["authenticated"] is True   # the server picks it up
    rc, text = matsne_api._login_attempt_text(USER, "wrong", make_api=lambda **kw: Site(**kw))
    assert rc == 1 and "bad_credentials" in text and "wrong" not in text and USER not in text


def test_login_window_is_a_separate_process_off_the_mcp_pipes(monkeypatch):
    import subprocess
    monkeypatch.setitem(matsne_api._LOGIN_WINDOW, "proc", None)
    calls = []

    def popen(args, **kw):
        calls.append((args, kw))
        return FakeProc(None)                                            # still open after `wait`
    res = matsne_api.open_login_window(popen=popen, wait=0.01)
    assert res["opened"] is True and "never into the chat" in res["message"] and "check=true" in res["message"]
    args, kw = calls[0]
    assert args[-1] == "--login-gui" and args[-2].endswith("matsne_api.py")
    assert kw["stdin"] is kw["stdout"] is kw["stderr"] is subprocess.DEVNULL   # never the MCP stdio pipes
    again = matsne_api.open_login_window(popen=popen, wait=0.01)
    assert again["already_open"] is True and len(calls) == 1             # one window at a time
    monkeypatch.setitem(matsne_api._LOGIN_WINDOW, "proc", None)
    headless = matsne_api.open_login_window(popen=lambda a, **k: FakeProc(3), wait=0.01)
    assert headless["opened"] is False and "no window" in headless["error"]
    assert headless["terminal_command"] == matsne_api.login_command() and MATSNE_USER_ENV in headless["alternative"]


def test_paywall_offer_names_the_login_window(monkeypatch):
    no_env(monkeypatch)
    doc = Site().get_full_text(DOC)
    assert "matsne_login_window" in doc["access_warning"]
    assert "matsne_login_window" in Site().account_status()["how_to_enable"]
    import mcp_server
    tool = {t.name: t for t in __import__("asyncio").run(mcp_server.app.list_tools())}["matsne_login_window"]
    assert "never ask" in tool.description and "INTO THAT WINDOW" in tool.description


def test_failed_env_login_points_to_the_window_and_the_window_session_then_wins(monkeypatch):
    """Live 2026-12-01 in opencode: the MATSNE_* login ended login_unconfirmed and the agent offered a
    useless check=true retry.  Now how_to_enable names the window, and a window sign-in is picked up
    even though the env login stays failed (fatal, never resubmitted)."""
    no_env(monkeypatch)
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, USER)
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, PASS)
    world = World()
    server = Site(world=world)
    server.post_answer = PAYWALLED                                       # unconfirmed
    status = server.account_status(check=True)
    assert status["error_code"] == "login_unconfirmed" and "matsne_login_window" in status["error"]
    how = status["how_to_enable"]
    assert "NOT retried" in how and "call matsne_login_window NOW" in how
    rc, _ = matsne_api._login_attempt_text(USER, PASS, make_api=lambda **kw: Site(world=world, **kw))
    assert rc == 0                                                       # the user signs in in the window
    after = server.account_status(check=True)
    assert after["authenticated"] is True and after["session_source"] == "saved_file"
    assert len(server.posts) == 1 and "how_to_enable" not in after       # env login never resubmitted


# ── "Remember password" (OS credential store; a fake one here) ──────────────

class FakeStore:
    name = "windows_credential_manager"

    def __init__(self):
        self.value = None

    def read(self):
        return self.value

    def write(self, user, pw):
        self.value = (user, pw)
        return True

    def delete(self):
        had, self.value = self.value is not None, None
        return had


def fake_store(monkeypatch):
    no_env(monkeypatch)
    monkeypatch.setitem(os.environ, "ORDO_CREDENTIAL_STORE", "")
    store = FakeStore()
    monkeypatch.setattr(matsne_api, "_CRED_BACKEND_OVERRIDE", store)
    return store


def test_remembered_password_signs_the_server_in_again_when_the_session_ends(monkeypatch):
    store = fake_store(monkeypatch)
    world = World()
    rc, text = matsne_api._login_attempt_text(USER, "wrong", make_api=lambda **kw: Site(world=world, **kw),
                                              remember=True)
    assert rc == 1 and store.value is None                               # never remembered on a failure
    rc, text = matsne_api._login_attempt_text(USER, PASS, make_api=lambda **kw: Site(world=world, **kw),
                                              remember=True)
    assert rc == 0 and store.value == (USER, PASS) and "password remembered" in text
    assert USER not in text and PASS not in text
    server = Site(world=world)
    status = server.account_status()
    assert status["remembered_password"] is True and status["credential_source"] == "windows_credential_manager"
    no_secrets(status)
    assert server.get_full_text(DOC)["authenticated"] is True and server.posts == []   # the saved session first
    server.signed_in = False                                             # matsne ends the session
    again = server.get_full_text(DOC)
    assert again["authenticated"] is True and len(server.posts) == 1     # re-login by itself, no window
    sent = server.posts[0]
    assert (sent["name"], sent["pass"]) == (USER, PASS)
    st = server.account_status()
    assert st["session_source"] == "windows_credential_manager" and "how_to_enable" not in st
    no_secrets(st, again)


def test_unticking_remember_forgets_and_logout_forgets(monkeypatch):
    store = fake_store(monkeypatch)
    world = World()
    make = lambda **kw: Site(world=world, **kw)
    assert matsne_api._login_attempt_text(USER, PASS, make_api=make, remember=True)[0] == 0 and store.value
    rc, text = matsne_api._login_attempt_text(USER, PASS, make_api=make, remember=False)
    assert rc == 0 and store.value is None and "remembered password deleted" in text
    assert matsne_api._login_attempt_text(USER, PASS, make_api=make, remember=True)[0] == 0 and store.value
    lines = []
    assert matsne_api._cli_logout(make_api=lambda: Site(world=world), out=lines.append) == 0
    assert store.value is None and any("remembered password deleted" in x for x in lines)
    assert Site(world=world).account_status()["remembered_password"] is False


def test_credential_store_off_switch_and_environment_wins(monkeypatch):
    store = fake_store(monkeypatch)
    store.value = ("store-user", "store-pass")
    assert Site()._credentials() == ("store-user", "store-pass")
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, USER)
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, PASS)
    assert Site()._credentials() == (USER, PASS) and Site()._credential_source() == "environment"
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, "")
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, "")
    monkeypatch.setitem(os.environ, "ORDO_CREDENTIAL_STORE", "off")
    assert Site()._credentials() == ("", "") and not Site().auth_configured()


def test_login_cli_cancel_sends_nothing():
    lines, made = [], []
    rc = matsne_api._cli_login(make_api=lambda **kw: made.append(1), ask=lambda _: USER,
                               ask_secret=lambda _: "", out=lines.append)
    assert rc == 2 and made == [] and "cancelled" in lines[-1]


# ── `--login` success, the saved session in the server, expiry, env fallback, `--logout` ──

def _login(world):
    lines = []
    rc = matsne_api._cli_login(make_api=lambda **kw: Site(world=world, **kw), ask=lambda _: USER,
                               ask_secret=lambda _: PASS, out=lines.append)
    return rc, lines


def test_login_cli_saves_only_the_session_cookie_outside_the_repo(monkeypatch):
    no_env(monkeypatch)
    world = World()
    rc, lines = _login(world)
    text = "\n".join(lines)
    assert rc == 0 and "RESULT: OK" in text and "consolidated text served" in text
    path = Path(matsne_api.session_file_path())
    repo = Path(matsne_api.__file__).resolve().parent
    assert path.exists() and repo not in path.resolve().parents
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data["cookies"] == {SESS: "session-token-1"} and data["saved_at"] and data["site"] == MatsneAPI.BASE
    assert USER not in raw and PASS not in raw and "pass" not in data and "name" not in data
    if os.name != "nt":
        assert (path.stat().st_mode & 0o777) == 0o600
    for secret in (USER, PASS, "session-token"):
        assert secret not in text


def test_server_uses_the_saved_session_and_reads_the_consolidated_text(monkeypatch):
    no_env(monkeypatch)
    world = World()
    assert _login(world)[0] == 0
    server = Site(world=world)                                           # a different process: no credentials
    assert server.account_status()["saved_session"]["state"] == "not_checked_yet"
    assert "paywalled" not in server.get_article("1145", doc_id=CIVIL) and "/ka/user" not in server.gets
    text = server.get_full_text(DOC)
    assert text["authenticated"] is True and "paywalled" not in text and "ვერსია 31" in text["text"]
    assert server.posts == [] and server.gets.count("/ka/user") == 1
    status = server.account_status()
    assert status["state"] == "ok" and status["session_source"] == "saved_file"
    assert status["saved_session"]["state"] == "ok" and "how_to_enable" not in status
    art = server.get_article("2", doc_id=DOC, publication=30)
    assert "ვერსია 30" in art["text"] and server.gets.count("/ka/user") == 1
    no_secrets(status, text, art, repr(server))


def test_expired_saved_session_is_reported_once_with_the_login_command(monkeypatch):
    no_env(monkeypatch)
    world = World()
    assert _login(world)[0] == 0
    world.sessions.clear()                                               # matsne ended the session
    server = Site(world=world)
    first = server.get_full_text(DOC)
    assert first["authenticated"] is False and first["paywalled"] is True
    err = first["login_error"]
    assert err["error_code"] == "saved_session_expired" and matsne_api.login_command() in err["error"]
    for _ in range(3):
        server.get_full_text(DOC)
        server.account_status(check=True)
    assert server.gets.count("/ka/user") == 1 and server.posts == []    # checked once, never looped
    status = server.account_status()
    assert status["error_code"] == "saved_session_expired" and status["saved_session"]["state"] == "expired"
    assert matsne_api.login_command() in status["how_to_enable"] and "never typed into the chat" in status["how_to_enable"]
    # the user runs --login again: picked up on the next need, without a restart
    assert _login(world)[0] == 0
    p = matsne_api.session_file_path()
    os.utime(p, (time.time() + 5, time.time() + 5))
    assert server.get_full_text(DOC)["authenticated"] is True and server.account_status()["session_source"] == "saved_file"
    # ... and a session that ends WHILE in use is reported once, too
    server.signed_in = False
    lost = server.get_full_text(DOC)
    assert lost["login_error"]["error_code"] == "saved_session_expired" and server.gets.count("/ka/user") == 2
    server.get_full_text(DOC)
    assert server.gets.count("/ka/user") == 2


def test_env_login_is_the_fallback_after_an_expired_saved_session(monkeypatch):
    no_env(monkeypatch)
    world = World()
    assert _login(world)[0] == 0
    world.sessions.clear()
    monkeypatch.setitem(os.environ, MATSNE_USER_ENV, USER)
    monkeypatch.setitem(os.environ, MATSNE_PASS_ENV, PASS)
    server = Site(world=world)
    text = server.get_full_text(DOC)
    assert text["authenticated"] is True and len(server.posts) == 1
    status = server.account_status()
    assert status["session_source"] == "environment" and status["saved_session"]["state"] == "expired"
    no_secrets(status, text)


def test_unreadable_saved_session_file_stays_anonymous(monkeypatch):
    no_env(monkeypatch)
    p = Path(matsne_api.session_file_path())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text('{"cookies": {"not_a_session": "x"}}', encoding="utf-8")
    server = Site()
    doc = server.get_full_text(DOC)
    assert doc["paywalled"] is True and "/ka/user" not in server.gets and server.posts == []
    assert server.account_status()["saved_session"]["state"] == "invalid"


def test_paywalled_result_offers_the_paid_mode_with_this_install_command(monkeypatch):
    no_env(monkeypatch)
    doc = Site().get_full_text(DOC)
    cmd = matsne_api.login_command()
    assert cmd.endswith("run python matsne_api.py --login") and str(Path(matsne_api.__file__).resolve().parent) in cmd
    assert "OFFER" in doc["access_warning"] and cmd in doc["access_warning"]
    assert "never in the chat" in doc["access_warning"]
    status = Site().account_status()
    assert cmd in status["how_to_enable"] and status["login_command"] == cmd


def test_logout_ends_the_session_and_deletes_the_file(monkeypatch):
    no_env(monkeypatch)
    world = World()
    assert _login(world)[0] == 0 and world.sessions
    lines = []
    assert matsne_api._cli_logout(make_api=lambda: Site(world=world), out=lines.append) == 0
    assert not os.path.exists(matsne_api.session_file_path()) and not world.sessions
    assert "matsne session ended: yes" in lines[-1] and "session-token" not in lines[-1]
    lines.clear()
    assert matsne_api._cli_logout(make_api=lambda: Site(world=world), out=lines.append) == 0
    assert "no saved session" in lines[-1]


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
