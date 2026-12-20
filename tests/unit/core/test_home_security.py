"""``remo home``'s sign-in and request checks (spec 042 FR-004, FR-004a, FR-040, FR-041, FR-044)."""

from __future__ import annotations

import re

import pytest

from remo_cli.core import home_security
from remo_cli.core.home_security import CODE_TTL_S, MAX_CODES, HomeSession, redact


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def session(clock: Clock) -> HomeSession:
    return HomeSession(41234, clock=clock)


def test_the_session_names_its_origin_host_and_cookie_after_its_port(session: HomeSession) -> None:
    assert session.port == 41234
    assert session.origin == "http://127.0.0.1:41234"
    assert session.host_header == "127.0.0.1:41234"
    assert session.cookie_name == "remo_home_41234"


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_a_port_outside_1_to_65535_is_refused(port: int) -> None:
    with pytest.raises(ValueError):
        HomeSession(port)


def test_a_code_redeems_once(session: HomeSession) -> None:
    code = session.issue_code()
    sid = session.redeem(code)
    assert sid is not None
    assert session.redeem(code) is None  # used
    assert code not in session.codes


def test_an_unknown_empty_or_missing_code_fails(session: HomeSession) -> None:
    session.issue_code()
    assert session.redeem("not-a-code") is None
    assert session.redeem("") is None
    assert session.redeem(None) is None


def test_a_code_older_than_five_minutes_fails(session: HomeSession, clock: Clock) -> None:
    assert CODE_TTL_S == 300.0
    code = session.issue_code()
    clock.now += 299.0
    still = session.issue_code()
    clock.now += 2.0  # the first is now 301 s old, the second 2 s
    assert session.redeem(code) is None
    assert session.redeem(still) is not None


def test_at_most_eight_codes_are_outstanding_and_the_oldest_is_dropped(
    session: HomeSession,
) -> None:
    codes = [session.issue_code() for _ in range(MAX_CODES + 2)]
    assert len(session.codes) == MAX_CODES == 8
    assert session.redeem(codes[0]) is None
    assert session.redeem(codes[1]) is None
    assert session.redeem(codes[-1]) is not None


def test_codes_tokens_and_sessions_carry_at_least_128_bits(session: HomeSession) -> None:
    code = session.issue_code()
    sid = session.redeem(code)
    assert sid is not None
    for secret in (code, sid, session.csrf_token):
        assert re.fullmatch(r"[A-Za-z0-9_-]{22,}", secret)  # >= 16 bytes of base64url
        assert len(secret) >= 43  # 32 bytes: 256 bits


def test_secrets_come_from_the_secrets_module(
    monkeypatch: pytest.MonkeyPatch, clock: Clock
) -> None:
    calls: list[int] = []
    real = home_security.secrets.token_urlsafe

    def spy(n: int = 32) -> str:
        calls.append(n)
        return real(n)

    monkeypatch.setattr(home_security.secrets, "token_urlsafe", spy)
    s = HomeSession(5000, clock=clock)
    s.redeem(s.issue_code())
    assert len(calls) == 3 and all(n >= 16 for n in calls)  # token, code, session id


def test_each_session_has_its_own_token_and_codes(clock: Clock) -> None:
    a, b = HomeSession(5001, clock=clock), HomeSession(5002, clock=clock)
    assert a.csrf_token != b.csrf_token
    assert a.cookie_name != b.cookie_name
    code = a.issue_code()
    assert b.redeem(code) is None


def test_cookie_header_attributes(session: HomeSession) -> None:
    cookie = session.cookie_header("abc")
    assert cookie == "remo_home_41234=abc; HttpOnly; SameSite=Strict; Path=/"
    assert "Domain" not in cookie and "Max-Age" not in cookie and "Expires" not in cookie


def test_session_cookie_is_found_among_other_cookies(session: HomeSession) -> None:
    sid = session.redeem(session.issue_code())
    assert sid is not None
    assert session.check_session(f"theme=dark; remo_home_41234={sid}; other=1")
    assert session.check_session(f"remo_home_41234={sid}")


def test_a_same_named_cookie_set_by_another_loopback_server_does_not_hide_the_session(
    session: HomeSession,
) -> None:
    # Cookies are not scoped by port: another server on 127.0.0.1 can set
    # remo_home_41234 with a longer path, which the browser sends first.
    sid = session.redeem(session.issue_code())
    assert session.check_session(f"remo_home_41234=planted; remo_home_41234={sid}")
    assert not session.check_session("remo_home_41234=planted; remo_home_41234=other")


def test_cookie_of_another_ports_name_does_not_authenticate(session: HomeSession) -> None:
    sid = session.redeem(session.issue_code())
    assert not session.check_session(f"remo_home_9999={sid}")
    other = HomeSession(9999)
    other_sid = other.redeem(other.issue_code())
    assert not session.check_session(f"remo_home_41234={other_sid}")


@pytest.mark.parametrize(
    "header", [None, "", "remo_home_41234=", "remo_home_41234", "x=y; =", ";;;"]
)
def test_missing_or_empty_cookie_fails(session: HomeSession, header: str | None) -> None:
    session.redeem(session.issue_code())
    assert not session.check_session(header)


def test_a_tampered_session_id_fails(session: HomeSession) -> None:
    sid = session.redeem(session.issue_code())
    assert sid is not None
    assert not session.check_session(f"remo_home_41234={sid[:-1]}X")
    assert not session.check_session(f"remo_home_41234={sid}x")
    assert not session.check_session(f"remo_home_41234={sid.upper()}")


def test_token_comparison_is_constant_time(
    session: HomeSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[bytes, bytes]] = []
    real = home_security.hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        seen.append((a, b))
        return real(a, b)

    monkeypatch.setattr(home_security.hmac, "compare_digest", spy)
    assert session.check_token(session.csrf_token)
    assert seen and seen[0][0] == session.csrf_token.encode()
    seen.clear()
    assert not session.check_token("wrong")
    assert seen  # compared, not short-circuited on content


@pytest.mark.parametrize("supplied", [None, "", "x" * 43])
def test_empty_missing_or_wrong_token_fails(session: HomeSession, supplied: str | None) -> None:
    assert not session.check_token(supplied)


def test_host_must_be_exactly_the_loopback_address_and_port(session: HomeSession) -> None:
    assert session.check_host("127.0.0.1:41234")
    for bad in (
        None,
        "",
        "localhost:41234",
        "127.0.0.1",
        "127.0.0.1:41235",
        "evil.test",
        "p0123456789ab.h0123456789.localhost:41234",
        "127.0.0.1:41234.evil.test",
    ):
        assert not session.check_host(bad)


def test_origin_must_be_homes_own_and_fetch_site_same_origin(session: HomeSession) -> None:
    assert session.check_origin("http://127.0.0.1:41234", None)
    assert session.check_origin("http://127.0.0.1:41234", "same-origin")
    for origin in (
        None,
        "",
        "null",
        "http://evil.test",
        "http://127.0.0.1:41235",
        "http://localhost:41234",
        "http://p0123456789ab.h0123456789.localhost:41234",
        "https://127.0.0.1:41234",
    ):
        assert not session.check_origin(origin, "same-origin")
    for site in ("cross-site", "same-site", "none", ""):
        assert not session.check_origin("http://127.0.0.1:41234", site)


def test_login_link_carries_the_code_on_homes_origin(session: HomeSession) -> None:
    assert session.login_link("abc") == "http://127.0.0.1:41234/login?c=abc"


def test_redact_hides_codes_secrets_and_the_token() -> None:
    text = "GET /login?c=AAAA1111 then http://p0123456789ab.h0123456789.localhost:5/_remo/login?s=SECRET123456789012 and TOKENVALUE"
    out = redact(text, token="TOKENVALUE")
    assert "AAAA1111" not in out and "SECRET123456789012" not in out and "TOKENVALUE" not in out
    assert "c=[redacted]" in out and "s=[redacted]" in out


def test_redact_also_applies_the_shared_sanitizer() -> None:
    out = redact("token ghp_abcdefghijklmnopqrstuvwxyz0123456789 leaked")
    assert "ghp_abcdefghijklmnopqrstuvwxyz0123456789" not in out


def test_redact_hides_the_token_fragment_of_the_sign_in_redirect() -> None:
    # #383: the token travels in "/#t=TOKEN"; even without the token at hand it is hidden.
    out = redact("Location: /#t=AbC_def-123 sent")
    assert "AbC_def-123" not in out and "t=[redacted]" in out


def test_a_page_on_another_loopback_port_is_same_site_but_not_same_origin(
    session: HomeSession,
) -> None:
    # Sites ignore the port, so a page on 127.0.0.1:<other> is "same-site" with Home.
    # Its browser sends its own Origin; neither that nor "same-site" passes (#383).
    sibling = "http://127.0.0.1:8080"
    for site in (None, "same-site", "same-origin", "cross-site"):
        assert not session.check_origin(sibling, site)
    assert not session.check_origin(session.origin, "same-site")
