"""Strict shared CSV account-file reader for all cloud platforms."""
import csv
import os

LEGACY_FIELDS = ("account_id", "platform", "server", "name", "user_id", "credential", "stuid", "stoken", "mid", "games", "enabled", "remark")
FIELDS = (
    "account_id", "platform", "server", "name", "user_id", "credential",
    "stuid", "stoken", "mid", "games", "enabled", "remark",
    "device_manufacturer", "device_model", "device_code", "android_version",
    "android_sdk", "device_fingerprint", "app_install_id",
)


def validate_device_identity(row, platform, line_number=None):
    required = ("device_manufacturer", "device_model", "android_version")
    missing = [key for key in required if not str(row.get(key) or "").strip()]
    if missing:
        where = " 第 %s 行" % line_number if line_number is not None else ""
        labels = {
            "device_manufacturer": "device_manufacturer（手机厂商）",
            "device_model": "device_model（手机型号）",
            "android_version": "android_version（Android 版本）",
        }
        raise ValueError("%s accounts.csv%s 缺少必需的设备字段：%s；拒绝发送签到请求。"
                         % (platform, where, "、".join(labels[key] for key in missing)))
    model = str(row["device_model"]).strip()
    manufacturer = str(row["device_manufacturer"]).strip()
    android = str(row["android_version"]).strip()
    if len(model) > 128 or len(manufacturer) > 64 or len(android) > 16:
        raise ValueError("%s accounts.csv 设备字段长度无效；拒绝发送签到请求。" % platform)
    optional_limits = {
        "device_code": 64,
        "android_sdk": 8,
        "device_fingerprint": 256,
        "app_install_id": 128,
    }
    for key, limit in optional_limits.items():
        value = str(row.get(key) or "").strip()
        if len(value) > limit or any(ord(ch) < 32 for ch in value):
            raise ValueError("%s accounts.csv 设备字段 %s 长度或字符无效；拒绝发送签到请求。" % (platform, key))
    if any(ord(ch) < 32 for ch in model + manufacturer + android):
        raise ValueError("%s accounts.csv 设备字段包含非法控制字符；拒绝发送签到请求。" % platform)
    return {"device_manufacturer": manufacturer, "device_model": model, "android_version": android}



def parse_enabled(value, platform, line_number=None):
    """Parse CSV booleans strictly; never silently turn malformed values into disabled accounts."""
    normalized = str(value or "").strip().lower()
    if normalized in ("1", "true"):
        return True
    if normalized in ("0", "false"):
        return False
    where = " 第 %s 行" % line_number if line_number is not None else ""
    raise ValueError("%s accounts.csv%s enabled 必须为 true/false/1/0，当前值：%r"
                     % (platform, where, value))


def parse_game_selection(value, allowed_games, platform, line_number=None):
    """Parse the shared pipe-separated game list and reject unsupported or duplicate keys."""
    items = [part.strip() for part in str(value or "").split("|") if part.strip()]
    where = " 第 %s 行" % line_number if line_number is not None else ""
    if len(items) != len(set(items)):
        raise ValueError("%s accounts.csv%s games 包含重复游戏键" % (platform, where))
    invalid = sorted(set(items) - set(allowed_games))
    if invalid:
        raise ValueError("%s accounts.csv%s games 包含不支持的游戏：%s"
                         % (platform, where, "|".join(invalid)))
    return set(items)


def validate_unique_account_fields(rows, platform, user_id_scope=None):
    """Share duplicate-ID, credential and platform-user checks across runners."""
    account_ids, credentials, user_ids = set(), set(), set()
    for line, row in enumerate(rows, start=2):
        account_id = str(row.get("account_id") or "").strip()
        credential = str(row.get("credential") or "").strip()
        user_id = str(row.get("user_id") or "").strip()
        if not account_id or account_id in account_ids:
            raise ValueError("%s accounts.csv 第 %d 行账号 ID 为空或重复" % (platform, line))
        if credential and credential in credentials:
            raise ValueError("%s accounts.csv 存在重复凭据；拒绝重复执行" % platform)
        if user_id:
            scope = str(row.get(user_id_scope) or "") if user_id_scope else ""
            user_key = (scope, user_id)
            if user_key in user_ids:
                raise ValueError("%s accounts.csv 存在重复 user_id；拒绝重复执行" % platform)
            user_ids.add(user_key)
        account_ids.add(account_id)
        if credential:
            credentials.add(credential)


def read_account_rows(path, expected_platform):
    if not os.path.isfile(path):
        raise FileNotFoundError("缺少必需的 accounts.csv；云函数只支持 CSV 账号")
    if os.path.getsize(path) > 2 * 1024 * 1024:
        raise ValueError("accounts.csv 超过 2 MB，已停止执行")
    with open(path, "r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        header = tuple(reader.fieldnames or ())
        if header not in (FIELDS, LEGACY_FIELDS):
            raise ValueError("accounts.csv 表头不匹配；仅支持当前 CSV 格式及 12 列 CSV 升级格式，拒绝 YAML/JSON 等旧配置")
        rows = []
        for line, raw in enumerate(reader, start=2):
            if None in raw or any(value is None for value in raw.values()):
                raise ValueError("accounts.csv 第 %d 行字段数量错误" % line)
            row = {key: str(raw.get(key) or "").strip() for key in FIELDS}
            if not any(row.values()):
                continue
            if len(row["account_id"]) > 128 or any(ord(ch) < 32 for ch in row["account_id"]):
                raise ValueError("accounts.csv 第 %d 行 account_id 长度或字符无效" % line)
            if row["platform"] != expected_platform:
                raise ValueError("accounts.csv 第 %d 行平台不属于当前函数" % line)
            if any("\n" in value or "\r" in value for value in row.values()):
                raise ValueError("accounts.csv 第 %d 行包含非法换行字段" % line)
            rows.append(row)
            if len(rows) > 100:
                raise ValueError("accounts.csv 超过 100 个账号")
    return rows
