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
            if row["platform"] != expected_platform:
                raise ValueError("accounts.csv 第 %d 行平台不属于当前函数" % line)
            if any("\n" in value or "\r" in value for value in row.values()):
                raise ValueError("accounts.csv 第 %d 行包含非法换行字段" % line)
            rows.append(row)
            if len(rows) > 100:
                raise ValueError("accounts.csv 超过 100 个账号")
    return rows
