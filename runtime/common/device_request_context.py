"""Per-account device metadata propagation for outbound HTTP requests.

The context is scoped to one account execution. Existing platform User-Agent
strings are preserved and receive a compact device suffix; explicit headers
also expose the same metadata to APIs that accept device headers.
"""
from contextlib import contextmanager
import re
import threading

_state = threading.local()
_patched = False


def _device_suffix(device):
    manufacturer = str(device.get("device_manufacturer") or "").strip()
    model = str(device.get("device_model") or "").strip()
    android = str(device.get("android_version") or "").strip()
    identity = " ".join(part for part in (manufacturer, model) if part)
    if not identity:
        return ""
    suffix = identity
    if android:
        suffix += " Android/" + android
    return suffix


def _decorate(headers):
    device = getattr(_state, "device", None)
    if not device:
        return headers
    result = dict(headers or {})
    manufacturer = str(device.get("device_manufacturer") or "").strip()
    model = str(device.get("device_model") or "").strip()
    suffix = _device_suffix(device)
    if not suffix:
        return result
    if model:
        result.setdefault("X-Device-Model", model)
    if manufacturer:
        result.setdefault("X-Device-Manufacturer", manufacturer)
    if device.get("device_code"):
        result.setdefault("X-Device-Code", str(device["device_code"]).strip())
    if device.get("android_version"):
        result.setdefault("X-Android-Version", str(device["android_version"]).strip())
    ua_key = next((key for key in result if key.lower() == "user-agent"), "User-Agent")
    current = str(result.get(ua_key) or "").strip()
    marker = "Device/" + suffix
    if marker not in current:
        result[ua_key] = (current + " " if current else "") + marker
    return result


def _install_request_hooks():
    global _patched
    if _patched:
        return
    _patched = True
    try:
        import requests
        original = requests.Session.request

        def requests_request(self, method, url, **kwargs):
            kwargs["headers"] = _decorate(kwargs.get("headers") or self.headers)
            return original(self, method, url, **kwargs)

        requests.Session.request = requests_request
    except ImportError:
        pass
    try:
        import httpx
        original_httpx = httpx.Client.request

        def httpx_request(self, method, url, **kwargs):
            kwargs["headers"] = _decorate(kwargs.get("headers") or self.headers)
            return original_httpx(self, method, url, **kwargs)

        httpx.Client.request = httpx_request
    except ImportError:
        pass


@contextmanager
def account_device_context(row):
    """Apply one CSV account's device identity only during its own requests."""
    _install_request_hooks()
    previous = getattr(_state, "device", None)
    _state.device = {
        "device_manufacturer": str(row.get("device_manufacturer") or ""),
        "device_model": str(row.get("device_model") or ""),
        "device_code": str(row.get("device_code") or ""),
        "android_version": str(row.get("android_version") or ""),
    }
    try:
        yield
    finally:
        _state.device = previous


@contextmanager
def platform_user_agent_context(module, row):
    """Set a platform's static User-Agent before it signs/builds requests.

    This is used by Skland because its request signature is generated from
    platform headers. Mutating headers after Session.request would invalidate
    the signature, so update the source header dictionaries first.
    """
    suffix = _device_suffix({
        "device_manufacturer": row.get("device_manufacturer", ""),
        "device_model": row.get("device_model", ""),
        "android_version": row.get("android_version", ""),
    })
    if not suffix:
        yield
        return
    marker = "Device/" + suffix
    model = str(row.get("device_model") or "").strip()
    android = str(row.get("android_version") or "").strip()
    snapshots = []
    for value in vars(module).values():
        if not isinstance(value, dict):
            continue
        for key in list(value.keys()):
            if str(key).lower() != "user-agent":
                continue
            original = value[key]
            current = str(original or "").strip()
            updated = current
            if android:
                updated = re.sub(r"Android\\s+[0-9.]+", "Android " + android, updated, count=1)
            model_pattern = r"(Android\\s+[0-9.]+;\\s*)([^;]+?)(\\s+Build/)"
            updated, count = re.subn(model_pattern, lambda match: match.group(1) + model + match.group(3),
                                     updated, count=1) if model else (updated, 0)
            if count == 0 and marker not in updated:
                updated = (updated + " " if updated else "") + marker
            if updated != current:
                snapshots.append((value, key, original))
                value[key] = updated
    try:
        yield
    finally:
        for headers, key, original in reversed(snapshots):
            headers[key] = original
