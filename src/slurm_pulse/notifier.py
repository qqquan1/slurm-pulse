"""Bark (iOS) push notifications over HTTPS POST.

The device key is sent in the JSON body, never in the URL, and every error
message is reduced to a category (HTTP status / exception type) after
redaction.  Certificate verification stays enabled and redirects are refused
so a request that carries the key cannot be bounced to another origin.
"""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.parse
import urllib.request

from .config import NotifyConfig
from .models import Event
from .security import Secret, redact_secrets


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        """Refuse every redirect instead of forwarding the key elsewhere."""
        return None


class BarkNotifier:
    def __init__(self, config: NotifyConfig) -> None:
        self.config = config

    @property
    def key(self) -> str:
        value = self.config.bark_key
        if isinstance(value, Secret):
            return value.reveal().strip()
        return str(value or "").strip()

    @property
    def enabled(self) -> bool:
        return bool(self.key)

    def _redact(self, text: str) -> str:
        return redact_secrets(str(text), self.key)

    def push_url(self) -> str:
        """Return the HTTPS endpoint; the key and message are never in it."""
        raw = (self.config.bark_server or "https://api.day.app").strip()
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme.lower() != "https":
            raise ValueError("Bark server 必须使用 https://（已拒绝明文 HTTP）")
        if not parsed.hostname:
            raise ValueError("Bark server 缺少主机名")
        if parsed.username or parsed.password:
            raise ValueError("Bark server 不能包含用户名或密码")
        if parsed.query or parsed.fragment:
            raise ValueError("Bark server 不能包含查询参数或片段")
        path = parsed.path.rstrip("/")
        if not path.endswith("/push"):
            path += "/push"
        return urllib.parse.urlunsplit(("https", parsed.netloc, path, "", ""))

    def _build_opener(self) -> urllib.request.OpenerDirector:
        # An explicit default SSL context keeps certificate and hostname
        # verification on; it must never be replaced by an unverified context.
        context = ssl.create_default_context()
        return urllib.request.build_opener(
            _NoRedirect(),
            urllib.request.HTTPSHandler(context=context),
        )

    def build_request(
        self,
        title: str,
        body: str,
        *,
        sound: str = "bell",
        level: str = "active",
        url: str = "",
    ) -> urllib.request.Request:
        payload = {
            "device_key": self.key,
            "title": title,
            "body": body,
            "group": self.config.bark_group,
            "sound": sound,
            "level": level,
        }
        if url:
            payload["url"] = url
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return urllib.request.Request(
            self.push_url(),
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "slurm-pulse/0.1",
            },
        )

    def send(
        self,
        title: str,
        body: str,
        *,
        sound: str = "bell",
        level: str = "active",
        url: str = "",
    ) -> tuple[bool, str]:
        if not self.enabled:
            return True, "Bark is not configured; skipped."
        try:
            request = self.build_request(title, body, sound=sound, level=level, url=url)
        except ValueError as exc:
            return False, self._redact(f"Bark 配置无效：{exc}")
        try:
            opener = self._build_opener()
            with opener.open(request, timeout=10) as response:
                payload = response.read(64 * 1024).decode("utf-8", "replace")
            try:
                data = json.loads(payload)
                code = int(data.get("code", 200))
            except (ValueError, TypeError, AttributeError):
                code = 200
            if code == 200:
                return True, "sent"
            return False, f"Bark 返回非成功状态（code {code}）"
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                return False, f"Bark 请求被重定向，已拒绝（HTTP {exc.code}）"
            return False, f"Bark 请求失败（HTTP {exc.code}）"
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            return False, f"Bark 请求失败（{type(reason).__name__}）"
        except Exception as exc:  # noqa: BLE001 - never expose a raw response
            return False, self._redact(f"Bark 请求失败（{type(exc).__name__}）")

    def send_event(self, event: Event) -> bool:
        if not self.enabled:
            return True
        ok, _ = self.send(event.title, event.body, sound="bell", level="active")
        return ok

    def test(self) -> tuple[bool, str]:
        return self.send(
            "slurm-pulse 测试",
            "如果你看到这条消息，Bark 通知已经配置成功。",
            sound="bell",
            level="active",
        )
