import copy
import os

import config
import main
from account_csv_schema import read_account_rows, validate_device_identity, parse_enabled, parse_game_selection
from device_request_context import account_device_context

ROOT = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(ROOT, "config", "accounts.csv")
CN_GAMES = {"genshin", "honkai2", "honkai3rd", "tears_of_themis", "honkai_sr", "zzz"}
OS_GAMES = {"genshin", "honkai3rd", "tears_of_themis", "honkai_sr", "zzz"}


def load_accounts():
    """Read the only supported HoYoLAB account source: current 19-column accounts.csv."""
    rows = read_account_rows(CSV_PATH, "hoyolab")
    ids, credentials, user_ids = set(), set(), set()
    for line, row in enumerate(rows, start=2):
        if row["server"] not in ("cn", "os"):
            raise ValueError("accounts.csv 第 %d 行 server 必须为 cn/os" % line)
        if not row["account_id"] or row["account_id"] in ids:
            raise ValueError("accounts.csv 第 %d 行账号 ID 为空或重复" % line)
        active = parse_enabled(row["enabled"], "HoYoLAB", line)
        if active:
            validate_device_identity(row, "HoYoLAB", line)
        if active and not row["credential"]:
            raise ValueError("accounts.csv 第 %d 行启用账号缺少 credential" % line)
        if active and row["server"] == "cn" and not all(row[key] for key in ("stuid", "stoken", "mid")):
            raise ValueError("accounts.csv 第 %d 行国服账号缺少 stuid/stoken/mid" % line)
        allowed = CN_GAMES if row["server"] == "cn" else OS_GAMES
        games = parse_game_selection(row["games"], allowed, "HoYoLAB", line)
        if row["credential"] and row["credential"] in credentials:
            raise ValueError("accounts.csv 存在重复凭据；拒绝重复执行")
        if row["user_id"] and (row["server"], row["user_id"]) in user_ids:
            raise ValueError("accounts.csv 存在重复 user_id；拒绝重复执行")
        ids.add(row["account_id"])
        if row["credential"]:
            credentials.add(row["credential"])
        if row["user_id"]:
            user_ids.add((row["server"], row["user_id"]))
        row["games_set"] = games
        row["active"] = active
    return rows


def _make_config(base, row):
    """Build the in-memory task configuration directly from one CSV row."""
    data = copy.deepcopy(base)
    data["enable"] = True
    data.setdefault("account", {}).update({"cookie": "", "stuid": "", "stoken": "", "mid": ""})
    data.setdefault("games", {})
    data.setdefault("cloud_games", {})
    data.setdefault("mihoyobbs", {})
    data.setdefault("web_activity", {})
    # CSV only expresses game check-ins; do not inherit unrelated package tasks.
    data["mihoyobbs"]["enable"] = False
    data["web_activity"]["enable"] = False
    data["device"] = {
        "manufacturer": row.get("device_manufacturer", ""),
        "model": row.get("device_model", ""),
        "device_code": row.get("device_code", ""),
        "android_version": row.get("android_version", ""),
        "android_sdk": row.get("android_sdk", ""),
        "fingerprint": row.get("device_fingerprint", ""),
        "app_install_id": row.get("app_install_id", ""),
    }

    for region in ("cn", "os"):
        data["cloud_games"].setdefault(region, {})["enable"] = False
        for value in data["cloud_games"][region].values():
            if isinstance(value, dict) and "enable" in value:
                value["enable"] = False

    if row["server"] == "cn":
        data["account"].update({
            "cookie": row["credential"],
            "stuid": row["stuid"],
            "stoken": row["stoken"],
            "mid": row["mid"]
        })
        data["games"]["cn"]["enable"] = True
        data["games"]["os"]["enable"] = False
        for key, value in data["games"]["cn"].items():
            if isinstance(value, dict) and "checkin" in value:
                value["checkin"] = key in row["games_set"]
    else:
        data["account"].update({"cookie": "", "stuid": "", "stoken": "", "mid": ""})
        data["games"]["cn"]["enable"] = False
        data["games"]["os"]["enable"] = True
        data["games"]["os"]["cookie"] = row["credential"]
        for key, value in data["games"]["os"].items():
            if isinstance(value, dict) and "checkin" in value:
                value["checkin"] = key in row["games_set"]
        data["mihoyobbs"]["enable"] = False
        data["web_activity"]["enable"] = False
    return data


def run_accounts(context=None):
    rows = load_accounts()
    active = [row for row in rows if row["active"]]
    if not active:
        return 0, "accounts.csv 中没有启用的账号，未发送任何请求。"

    base = config.copy_config()
    original_loader = config.load_config
    original_serverless = config.serverless
    original_config = config.config
    results, failures, captcha = [], 0, False
    config.serverless = True
    try:
        for row in active:
            if not row["games_set"]:
                marker = "[账号上下文][account_id=%s][user_id=%s][name=%s]" % (
                    row["account_id"], row["user_id"], row["name"] or row["account_id"])
                print(marker, flush=True)
                message = "未选择任何签到游戏，未发送请求。"
                results.append((row, "skipped", message))
                print("[账号执行结束][account_id=%s][status=skipped] %s" % (row["account_id"], message), flush=True)
                continue
            account_config = _make_config(base, row)

            def load_current_csv_account(data=account_config):
                config.config = copy.deepcopy(data)
                return config.config

            config.load_config = load_current_csv_account
            marker = "[账号上下文][account_id=%s][user_id=%s][name=%s]" % (
                row["account_id"], row["user_id"], row["name"] or row["account_id"])
            print(marker, flush=True)
            try:
                with account_device_context(row):
                    status, message = main.main()
                if status not in (0, 1, 2, 3):
                    unknown_status = status
                    failures += 1
                    status = 1
                    message = "签到引擎返回未知状态码，按失败处理：%r；%s" % (unknown_status, message or "")
                elif status in (1, 2):
                    failures += 1
                if status == 3:
                    captcha = True
                message = message or "任务执行完成，但没有返回消息"
                results.append((row, status, message))
            except Exception as exc:
                failures += 1
                message = "[签到结果][其他] 签到失败：%s: %s" % (type(exc).__name__, exc)
                results.append((row, 1, message))
                print("[账号异常][account_id=%s] %s" % (row["account_id"], message), flush=True)
    finally:
        config.load_config = original_loader
        config.serverless = original_serverless
        config.config = original_config

    output = []
    for row, status, message in results:
        output.extend((
            "[账号上下文][account_id=%s][user_id=%s][name=%s]" % (
                row["account_id"], row["user_id"], row["name"] or row["account_id"]),
            message,
            "[账号执行结束][account_id=%s][status=%s]" % (row["account_id"], status)
        ))
    overall = 1 if failures == len(results) else 2 if failures else 3 if captcha else 0
    return overall, "\n".join(output)
