"""Login lockout per username and IP, and a per-IP failed-login guard, on top of django-axes."""
import ipaddress
import json
import logging
import re
import time

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger(__name__)

_INLINE_USERNAME = re.compile(r'username\s*:\s*"([^"]*)"')
_FAIL_KEY = "login_guard:fail:{}"
_SINCE_KEY = "login_guard:since:{}"
_COUNTED = "_login_guard_counted"


def _raw_json_body(request):
    if "json" not in request.META.get("CONTENT_TYPE", ""):
        return None
    try:
        return request.body
    except Exception:  # noqa: BLE001 — stream already read
        return None


def _json_body(request):
    raw = _raw_json_body(request)
    if not raw:
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _clean(username):
    return username.strip().lower() if isinstance(username, str) else None


def axes_username(request, credentials=None):
    if credentials and credentials.get("username") is not None:
        return _clean(credentials.get("username"))
    if request is None:
        return None
    body = _json_body(request)
    if not body:
        return None
    username = (body.get("variables") or {}).get("username") if isinstance(body.get("variables"), dict) else None
    if username is None:
        match = _INLINE_USERNAME.search(body.get("query") or "")
        username = match.group(1) if match else None
    return _clean(username)


def client_ip(request):
    if request is None:
        return None
    return (request.META.get("HTTP_X_REAL_IP") or request.META.get("REMOTE_ADDR") or "").strip() or None


def _enabled():
    return settings.LOGIN_LOCKOUT_BY != "ip" and settings.LOGIN_IP_FAILURE_LIMIT > 0


def _trusted(ip):
    if not ip:
        return True
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address in network for network in settings.LOGIN_TRUSTED_NETWORKS)


def _is_login(request):
    if request.method != "POST" or not request.path.rstrip("/").endswith("graphql"):
        return False
    raw = _raw_json_body(request)
    return bool(raw) and b"tokenAuth" in raw


def record_failure(sender, credentials=None, request=None, **kwargs):
    # openIMIS authenticates twice per login: count the request once
    if request is None or not _enabled() or getattr(request, _COUNTED, False):
        return
    setattr(request, _COUNTED, True)
    ip = client_ip(request)
    if _trusted(ip):
        return
    window = settings.LOGIN_IP_WINDOW_MINUTES * 60
    try:
        cache.add(_SINCE_KEY.format(ip), time.time(), window)
        cache.add(_FAIL_KEY.format(ip), 0, window)
        count = cache.incr(_FAIL_KEY.format(ip))
    except Exception:  # noqa: BLE001 — cache down: fail open
        logger.exception("login guard: could not count a failed login")
        return
    if count == settings.LOGIN_IP_FAILURE_LIMIT:
        logger.warning("login guard: %s failed logins from %s in %s min, logins from it blocked",
                       count, ip, settings.LOGIN_IP_WINDOW_MINUTES)


def blocked_minutes(ip):
    if not _enabled() or _trusted(ip):
        return None
    try:
        count = cache.get(_FAIL_KEY.format(ip)) or 0
        since = cache.get(_SINCE_KEY.format(ip))
    except Exception:  # noqa: BLE001 — cache down: fail open
        logger.exception("login guard: could not read the failed-login count")
        return None
    if count < settings.LOGIN_IP_FAILURE_LIMIT:
        return None
    window = settings.LOGIN_IP_WINDOW_MINUTES * 60
    left = window - (time.time() - since) if since else window
    return max(1, int(left // 60) + (1 if left % 60 else 0))


def lockout_response(request, credentials=None):
    minutes = max(1, int(settings.AXES_COOLOFF_TIME.total_seconds() // 60))
    return JsonResponse({"data": None, "errors": [{
        "message": f"Too many failed attempts. Try again in {minutes} minutes."
    }]})


class LoginIpGuardMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        from django.contrib.auth.signals import user_login_failed
        user_login_failed.connect(record_failure, dispatch_uid="openimis_login_guard_record_failure")

    def __call__(self, request):
        if _enabled() and _is_login(request):
            minutes = blocked_minutes(client_ip(request))
            if minutes:
                return JsonResponse({"data": None, "errors": [{
                    "message": f"Too many failed login attempts from this network. Try again in {minutes} minutes."
                }]})
        return self.get_response(request)
