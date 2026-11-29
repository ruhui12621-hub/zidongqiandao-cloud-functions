"""Compact, lossless account-result logging shared by both cloud functions."""
import re

def _field(value):
    return re.sub(r"[\\r\\n\\t]+", " ", str(value or "")).strip()

def emit_account_result(platform, account, raw_result, status):
    account_id = _field(account.get("account_id"))
    user_id = _field(account.get("platformUserId") or account.get("user_id"))
    name = _field(account.get("name"))
    print("[账号开始][平台=%s][account_id=%s][user_id=%s][name=%s]" % (_field(platform), account_id, user_id, name), flush=True)
    print("[原始返回开始][account_id=%s]" % account_id, flush=True)
    raw = "" if raw_result is None else str(raw_result)
    if raw:
        for line in raw.splitlines():
            print(line, flush=True)
    else:
        print("[空返回]", flush=True)
    print("[原始返回结束][account_id=%s]" % account_id, flush=True)
    labels = {"success": "成功", "failed": "失败", "skipped": "跳过", "challenge": "需要验证", "unknown": "状态未知"}
    print("[账号结果][平台=%s][account_id=%s][状态=%s]" % (_field(platform), account_id, labels.get(status, labels["unknown"])), flush=True)

def emit_run_summary(platform, total, success, failed, skipped, challenge=0):
    print("[运行汇总][平台=%s][账号总数=%d][成功=%d][失败=%d][跳过=%d][需验证=%d]" % (_field(platform), total, success, failed, skipped, challenge), flush=True)
