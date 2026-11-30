"""Shared, privacy-aware structured logging for both cloud functions."""
import re

STATUS_LABELS = {
    "success": "成功",
    "failed": "失败",
    "skipped": "跳过",
    "challenge": "需要验证",
    "unknown": "状态未知",
}

# Redact common credential forms without suppressing ordinary error messages.
_SECRET_ASSIGNMENT_RE = re.compile(
    r"(?i)(\b(?:cookie|set-cookie|token|stoken|access_token|refresh_token|"
    r"authorization|api[_-]?key|client[_-]?secret|password)\b\s*[:=]\s*)"
    r"([^\s,;]+)"
)
_BEARER_RE = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+")


def _field(value):
    """Keep marker fields on one line and prevent marker-delimiter injection."""
    value = str(value or "").replace("[", "（").replace("]", "）")
    return re.sub(r"[\r\n\t\x00-\x1f]+", " ", value).strip()


def redact_sensitive_text(value, secrets=None):
    text = "" if value is None else str(value)
    for secret in sorted({str(item) for item in (secrets or ()) if item}, key=len, reverse=True):
        if len(secret) >= 4:
            text = text.replace(secret, "[REDACTED]")
    text = _BEARER_RE.sub(r"\1[REDACTED]", text)
    return _SECRET_ASSIGNMENT_RE.sub(r"\1[REDACTED]", text)



def message_status(value):
    """Conservatively classify a platform message without guessing unknown text."""
    text = str(value or "").casefold()
    if any(item in text for item in ("需要验证", "验证码", "captcha", "challenge")):
        return "challenge"
    if any(item in text for item in ("签到失败", "失败了", "失败", "执行异常", "请求失败",
                                     "网络超时", "过期", "未授权", "错误", "timeout", "error",
                                     "failed", "traceback", "exception:")):
        return "failed"
    if any(item in text for item in ("签到成功", "已经签到", "已签到", "奖励领取成功")):
        return "success"
    return "unknown"


def message_indicates_failure(value):
    return message_status(value) == "failed"


def format_account_context(account):
    return "[账号上下文][account_id=%s][user_id=%s][name=%s]" % (
        _field(account.get("account_id")),
        _field(account.get("user_id") or account.get("platformUserId")),
        _field(account.get("name") or account.get("account_id")),
    )


def format_account_finish(account, status, duration_ms=None):
    duration = "[duration_ms=%d]" % max(0, int(duration_ms)) if isinstance(duration_ms, (int, float)) else ""
    return "[账号执行结束][account_id=%s][status=%s]%s" % (
        _field(account.get("account_id")), _field(status), duration
    )

def _status_label(status):
    return STATUS_LABELS.get(str(status or "unknown"), STATUS_LABELS["unknown"])


def emit_account_result(platform, account, raw_result, status, game_results=None, duration_ms=None):
    account_id = _field(account.get("account_id"))
    user_id = _field(account.get("platformUserId") or account.get("user_id"))
    name = _field(account.get("name"))
    platform = _field(platform)
    print("[账号开始][平台=%s][account_id=%s][user_id=%s][name=%s]" %
          (platform, account_id, user_id, name), flush=True)
    secrets = [account.get(key) for key in ("token", "credential", "cookie", "stoken")]
    print("[原始返回开始][account_id=%s]" % account_id, flush=True)
    raw = "" if raw_result is None else str(raw_result)
    if raw:
        for line in raw.splitlines():
            print(redact_sensitive_text(line, secrets), flush=True)
    else:
        print("[空返回]", flush=True)
    print("[原始返回结束][account_id=%s]" % account_id, flush=True)

    for result in game_results or ():
        game = _field(result.get("game"))
        if not game or game == "other":
            continue
        message = redact_sensitive_text(result.get("message", ""), secrets)
        game_duration = result.get("duration_ms")
        suffix = "[耗时毫秒=%d]" % max(0, int(game_duration)) if isinstance(game_duration, (int, float)) else ""
        print("[签到结果][account_id=%s][game=%s][状态=%s]%s %s" %
              (account_id, game, _status_label(result.get("status")), suffix, message.strip()), flush=True)

    duration_suffix = "[耗时毫秒=%d]" % max(0, int(duration_ms)) if isinstance(duration_ms, (int, float)) else ""
    print("[账号结果][平台=%s][account_id=%s][状态=%s]%s" %
          (platform, account_id, _status_label(status), duration_suffix), flush=True)


def emit_run_start(platform, total, enabled, disabled):
    print("[运行开始][平台=%s][账号总数=%d][启用=%d][禁用=%d]" %
          (_field(platform), int(total), int(enabled), int(disabled)), flush=True)


def emit_run_summary(platform, total, success, failed, skipped, challenge=0,
                     disabled=0, unknown=0, attempted=None, duration_ms=None):
    fields = (
        "[运行汇总][平台=%s][账号总数=%d][成功=%d][失败=%d][跳过=%d]"
        "[需验证=%d][状态未知=%d][禁用=%d]"
    ) % (_field(platform), int(total), int(success), int(failed), int(skipped),
         int(challenge), int(unknown), int(disabled))
    if attempted is not None:
        fields += "[实际执行=%d]" % int(attempted)
    if isinstance(duration_ms, (int, float)):
        fields += "[总耗时毫秒=%d]" % max(0, int(duration_ms))
    print(fields, flush=True)
