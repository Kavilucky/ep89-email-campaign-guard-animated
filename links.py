#!/usr/bin/env python3
"""Открывает ссылку из письма так, как её увидит чужой человек: без cookie и без входа."""
import re
import urllib.error
import urllib.parse
import urllib.request

LOGIN_RX = re.compile(r"(^|/)(log-?in|sign-?in|auth|account/login)(/|$)", re.I)
PASSWORD_FIELD_RX = re.compile(r"<input[^>]+type\s*=\s*[\"']?password", re.I)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def check_link(url, allowed_hosts, timeout=10, max_redirects=3):
    """Возвращает (ok, причина). Переходы разрешены только на хосты из allowed_hosts."""
    # Обработчика cookie нет намеренно: каждый запрос анонимный.
    opener = urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    for _ in range(max_redirects + 1):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.hostname not in allowed_hosts or parts.username:
            return False, "адрес не из списка разрешённых хостов"
        try:
            with opener.open(urllib.request.Request(url, headers={"User-Agent": "campaign-link-check"}), timeout=timeout) as res:
                body = res.read(131072).decode("utf-8", "replace")
                if res.status != 200:
                    return False, f"ответ {res.status}"
                if PASSWORD_FIELD_RX.search(body):
                    return False, "страница просит пароль"
                return True, "200"
        except urllib.error.HTTPError as err:
            location = err.headers.get("Location")
            if err.code in (301, 302, 303, 307, 308) and location:
                url = urllib.parse.urljoin(url, location)
                if LOGIN_RX.search(urllib.parse.urlsplit(url).path):
                    return False, "переход на страницу входа"
                continue
            return False, f"ответ {err.code}"
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False, "страница не открывается"
    return False, "слишком много переходов"
