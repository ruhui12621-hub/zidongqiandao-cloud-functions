"""Per-account device metadata propagation for outbound HTTP requests.

The context is scoped to one account execution. Existing platform User-Agent
strings are preserved and receive a compact device suffix; explicit headers
also expose the same metadata to APIs that accept device headers.
"""
from contextlib import contextmanager
import re
import threading

from account_csv_schema import validate_device_identity

_state = threading.local()
_patched = False
_patch_lock = threading.Lock()
_platform_header_lock = threading.RLock()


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


def _rewrite_android_user_agent(current, device):
    """Replace baked-in Android model/version with the CSV account identity."""
    model = str(device.get("device_model") or "").strip()
    android = str(device.get("android_version") or "").strip()
    updated = str(current or "").strip()
    if android:
        updated = re.sub(r"(Android\s+)[0-9.]+", lambda m: m.group(1) + android, updated, count=1)
    if model:
        # Replace explicit placeholder devices as well as hard-coded Android Build models.
        updated = re.sub(r"(?i)(?:Unspecified Device|CSV_DEVICE_REQUIRED)", lambda _: model, updated)
        pattern = r"(Android\s+[0-9.]+;\s*)([^;)]+?)(?=;|\)|\s+Build/)"
        updated, _ = re.subn(pattern, lambda m: m.group(1) + model, updated, count=1)
    return updated


def _decorate(headers):
    device = getattr(_state, "device", None)
    if not device:
        return headers
    result = dict(headers or {})
    manufacturer = str(device.get("device_manufacturer") or "").strip()
    model = str(device.get("device_model") or "").strip()
    suffix = _device_suffix(device)
    if not suffix:
        raise RuntimeError("账号设备身份缺失；已拒绝发送签到请求")
    if model:
        result["X-Device-Model"] = model
    if manufacturer:
        result["X-Device-Manufacturer"] = manufacturer
    if device.get("device_code"):
        result["X-Device-Code"] = str(device["device_code"]).strip()
    if device.get("android_version"):
        result["X-Android-Version"] = str(device["android_version"]).strip()
    ua_key = next((key for key in result if key.lower() == "user-agent"), "User-Agent")
    current = str(result.get(ua_key) or "").strip()
    updated = _rewrite_android_user_agent(current, device)
    marker = "Device/" + suffix
    if marker not in updated:
        updated = (updated + " " if updated else "") + marker
    result[ua_key] = updated
    if model and model not in updated:
        raise RuntimeError("CSV 手机型号未能写入 User-Agent；已拒绝发送签到请求")
    return result

def _install_request_hooks():
    global _patched
    with _patch_lock:
        if _patched:
            return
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
        _patched = True


@contextmanager
def account_device_context(row):
    """Apply one CSV account's device identity only during its own requests."""
    identity = validate_device_identity(row, "当前平台")
    _install_request_hooks()
    previous = getattr(_state, "device", None)
    _state.device = {
        **identity,
        "device_code": str(row.get("device_code") or "").strip(),
    }
    try:
        yield
    finally:
        _state.device = previous


@contextmanager
def platform_user_agent_context(module, row):
    """Set a CSV-sourced device identity and always restore global platform headers.

    The platform client stores User-Agent dictionaries globally, so serialize
    this context even though account execution is currently sequential. This
    prevents a future threaded runner from mixing two accounts' identities.
    """
    identity = validate_device_identity(row, "当前平台")
    device = {**identity, "device_code": str(row.get("device_code") or "").strip()}
    marker = "Device/" + _device_suffix(device)

    with _platform_header_lock:
        snapshots = []
        try:
            matched_user_agent = False
            for value in vars(module).values():
                if not isinstance(value, dict):
                    continue
                for key in list(value.keys()):
                    if str(key).lower() != "user-agent":
                        continue
                    matched_user_agent = True
                    original = value[key]
                    current = str(original or "").strip()
                    updated = _rewrite_android_user_agent(current, device)
                    if identity["device_model"] not in updated:
                        updated = (updated + " " if updated else "") + marker
                    if identity["device_model"] not in updated:
                        raise RuntimeError("CSV 手机型号未能写入平台 User-Agent；已拒绝发送签到请求")
                    if updated != current:
                        snapshots.append((value, key, original))
                        value[key] = updated
            if not matched_user_agent:
                raise RuntimeError("平台没有可更新的 User-Agent；已拒绝发送签到请求")
            yield
        finally:
            for headers, key, original in reversed(snapshots):
                headers[key] = original
