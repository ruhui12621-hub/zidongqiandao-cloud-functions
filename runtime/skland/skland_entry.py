import hashlib
import logging
import os

import skyland
from account_csv_schema import read_account_rows, validate_device_identity, parse_enabled, parse_game_selection
from device_request_context import platform_user_agent_context
from checkin_logging import emit_account_result, emit_run_summary

ROOT = os.path.dirname(os.path.abspath(__file__))
csv_config_path = os.path.join(ROOT, "code", "accounts.csv")
SUPPORTED_GAMES = {"arknights", "endfield"}
logging.getLogger().setLevel(logging.INFO)


def _stable_id(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _read_csv_accounts():
    accounts, ids, tokens, user_ids = [], set(), set(), set()
    for line, row in enumerate(read_account_rows(csv_config_path, "skland"), start=2):
        if row["server"]:
            raise ValueError("森空岛 accounts.csv 第 %d 行 server 字段必须为空" % line)
        token = row["credential"]
        games = sorted(parse_game_selection(row["games"], SUPPORTED_GAMES, "森空岛", line))
        if not row["account_id"] or row["account_id"] in ids:
            raise ValueError("森空岛 accounts.csv 第 %d 行账号 ID 为空或重复" % line)
        active = parse_enabled(row["enabled"], "森空岛", line)
        if active:
            validate_device_identity(row, "森空岛", line)
        if (active and not token) or any(ch.isspace() for ch in token):
            raise ValueError("森空岛 accounts.csv 第 %d 行启用账号 Token 无效" % line)
        if token and token in tokens:
            raise ValueError("森空岛 accounts.csv 存在重复 Token")
        if row["user_id"] and row["user_id"] in user_ids:
            raise ValueError("森空岛 accounts.csv 存在重复 user_id")
        ids.add(row["account_id"])
        if token:
            tokens.add(token)
        if row["user_id"]:
            user_ids.add(row["user_id"])
        accounts.append({
            "account_id": row["account_id"],
            "platformUserId": row["user_id"] or _stable_id(token),
            "name": row["name"], "token": token, "games": games,
            "enabled": active,
            "device_manufacturer": row["device_manufacturer"],
            "device_model": row["device_model"],
            "device_code": row["device_code"],
            "android_version": row["android_version"],
            "android_sdk": row["android_sdk"],
            "device_fingerprint": row["device_fingerprint"],
            "app_install_id": row["app_install_id"],
        })
    return accounts


def load_accounts():
    if not os.path.isfile(csv_config_path):
        raise FileNotFoundError("缺少必需的 code/accounts.csv；森空岛函数仅支持 CSV 账号配置")
    return _read_csv_accounts()

def start(account):
    try:
        with platform_user_agent_context(skyland, account):
            cred = skyland.get_cred_by_token(account["token"])
            success, messages = skyland.do_sign(cred, enabled_games=account["games"])
        message_list = [str(item) for item in (messages or [])]
        failed_messages = [item for item in message_list if "签到失败了" in item or "签到失败" in item]
        if not success or not message_list or failed_messages:
            detail = "；".join(failed_messages) if failed_messages else (
                "没有找到所选游戏的可签到角色" if not message_list else "平台返回执行失败"
            )
            raise RuntimeError(detail)
        return True, "\\n".join(message_list)
    except Exception as exc:
        logging.exception("森空岛账号 %s 执行失败", account.get("account_id", ""))
        return False, "签到失败：" + str(exc)


def handler(context=None):
    accounts = load_accounts()
    active = [account for account in accounts if account.get("enabled", True)]
    if not active:
        emit_run_summary("森空岛", 0, 0, 0, 0)
        return

    succeeded = failed = skipped = attempted = 0
    for account in active:
        if not account["games"]:
            skipped += 1
            emit_account_result("森空岛", account, "未选择任何签到游戏，未发送请求。", "skipped")
            continue
        attempted += 1
        success, message = start(account)
        if success:
            succeeded += 1
            result_status = "success"
        else:
            failed += 1
            result_status = "failed"
        emit_account_result("森空岛", account, message, result_status)

    emit_run_summary("森空岛", len(active), succeeded, failed, skipped)
    if attempted and failed == attempted:
        raise RuntimeError("所有实际执行的森空岛账号均签到失败")
