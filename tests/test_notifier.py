import json
import ssl
import urllib.error

import slurm_pulse.notifier as notifier_module
from slurm_pulse.config import NotifyConfig
from slurm_pulse.notifier import BarkNotifier

BARK_KEY = "BARKKEY-fake-9f3a7d"
SSH_PASSWORD = "SSH-PASS-fake-7c1e"


class FakeResponse:
    status = 200

    def __init__(self, payload: bytes = b'{"code":200}') -> None:
        self.payload = payload

    def read(self, size: int = -1) -> bytes:
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        return None


class FakeOpener:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.requests = []
        self.timeouts = []

    def open(self, request, timeout=10):
        self.requests.append(request)
        self.timeouts.append(timeout)
        if self.error is not None:
            raise self.error
        return FakeResponse()


def _notifier(**kwargs) -> BarkNotifier:
    values = {
        "bark_key": BARK_KEY,
        "bark_server": "https://bark.example.com/",
        "bark_group": "slurm-pulse",
    }
    values.update(kwargs)
    return BarkNotifier(NotifyConfig(**values))


def test_bark_key_and_body_are_not_in_the_url():
    notifier = _notifier()
    title = "任务完成"
    body = "train 1\n耗时 1h"
    request = notifier.build_request(title, body)

    assert request.get_method() == "POST"
    assert request.full_url == "https://bark.example.com/push"
    assert BARK_KEY not in request.full_url
    assert title not in request.full_url
    assert "train" not in request.full_url
    payload = json.loads(request.data.decode("utf-8"))
    assert payload["device_key"] == BARK_KEY
    assert payload["title"] == title
    assert payload["body"] == body
    assert SSH_PASSWORD not in request.data.decode("utf-8")


def test_bark_send_posts_and_does_not_use_get(monkeypatch):
    opener = FakeOpener()
    notifier = _notifier()
    monkeypatch.setattr(notifier, "_build_opener", lambda: opener)

    ok, detail = notifier.send("title", "body")

    assert ok and detail == "sent"
    assert len(opener.requests) == 1
    assert opener.requests[0].get_method() == "POST"
    assert BARK_KEY not in opener.requests[0].full_url


def test_bark_rejects_plain_http_and_unsafe_servers():
    for server in ("http://bark.example.com", "https://", "https://user:pass@bark.example.com"):
        notifier = _notifier(bark_server=server)
        request_error = None
        try:
            notifier.build_request("title", "body")
        except ValueError as exc:
            request_error = str(exc)
        assert request_error, server


def test_bark_refuses_redirects(monkeypatch):
    url = "https://bark.example.com/push"
    opener = FakeOpener(
        urllib.error.HTTPError(url, 302, "Found", {"Location": "https://evil.example"}, None)
    )
    notifier = _notifier()
    monkeypatch.setattr(notifier, "_build_opener", lambda: opener)

    ok, detail = notifier.send("title", "body")

    assert not ok
    assert "重定向" in detail
    assert "evil.example" not in detail


def test_bark_opener_uses_a_verifying_ssl_context(monkeypatch):
    called = []
    original = ssl.create_default_context

    def fake_context():
        called.append(True)
        return original()

    monkeypatch.setattr(notifier_module.ssl, "create_default_context", fake_context)
    notifier = _notifier()
    opener = notifier._build_opener()
    assert opener is not None
    assert called == [True]


def test_redirect_handler_refuses_to_forward_the_request():
    handler = notifier_module._NoRedirect()
    assert handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example") is None


def test_bark_error_is_redacted_even_when_encoded(monkeypatch):
    import urllib.parse

    encoded = urllib.parse.quote(BARK_KEY, safe="")
    opener = FakeOpener(OSError(f"failed for {BARK_KEY} and {encoded}"))
    notifier = _notifier()
    monkeypatch.setattr(notifier, "_build_opener", lambda: opener)

    ok, detail = notifier.send("title", "body")

    assert not ok
    assert BARK_KEY not in detail
    assert encoded not in detail
