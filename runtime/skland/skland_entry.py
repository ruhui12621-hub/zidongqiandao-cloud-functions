import logging
import os
import time

import skyland
from account_csv_schema import read_account_rows, validate_device_identity, parse_enabled, parse_game_selection
from device_request_context import platform_user_agent_context
from checkin_logging import (
    emit_account_result, emit_run_start, emit_run_summary,
    message_status, message_indicates_failure, redact_sensitive_text,
)

ROOT = os.path.dirname(os.path.abspath(__file__))
csv_config_path = os.path.join(ROOT, "code", "accounts.csv")
SUPPORTED_GAMES = {"arknights", "endfield"}
GAME_ALIASES = {
    "arknights": ("明日方舟", "Arknights"),
    "endfield": ("终末地", "Endfield"),
}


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
            # Never derive a display/platform user ID from the secret Token.
            "platformUserId": row["user_id"],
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
    return _read_csv_accounts()


def _game_results(messages, selected_games, account_status):
    grouped = {game: [] for game in selected_games}
    for message in messages:
        text = str(message)
        matches = [
            game for game, aliases in GAME_ALIASES.items()
            if any(alias.casefold() in text.casefold() for alias in aliases)
        ]
        if len(matches) == 1 and matches[0] in grouped:
            grouped[matches[0]].append(text)
        elif len(selected_games) == 1:
            grouped[selected_games[0]].append(text)

    results = []
    for game in selected_games:
        lines = grouped[game]
        status = message_status("\n".join(lines))
        if status == "unknown" and len(selected_games) == 1:
            status = account_status
        results.append({
            "game": game,
            "status": status,
            "message": " | ".join(lines) if lines else "没有找到可归属此游戏的签到日志",
        })
    return results


def start(account):
    started = time.monotonic()
    try:
        with platform_user_agent_context(skyland, account):
            cred = skyland.get_cred_by_token(account["token"])
            success, messages = skyland.do_sign(cred, enabled_games=account["games"])
        message_list = [str(item) for item in (messages or [])]
        combined = "\n".join(message_list)
        if any(marker in combined.casefold() for marker in ("需要验证", "验证码", "captcha", "challenge")):
            status = "challenge"
        elif not success or not message_list or message_indicates_failure(combined):
            status = "failed"
        else:
            status = "success"
        if not message_list:
            message_list = ["平台未返回签到详情"]
        results = _game_results(message_list, account["games"], status)
        return status, "\n".join(message_list), results, int((time.monotonic() - started) * 1000)
    except Exception as exc:
        error_detail = "%s: %s" % (type(exc).__name__, exc)
        logging.error("森空岛账号 %s 执行失败：%s", account.get("account_id", ""),
                      redact_sensitive_text(error_detail, [account.get("token")]))
        message = "签到失败：" + error_detail
        results = _game_results([message], account["games"], "failed")
        return "failed", message, results, int((time.monotonic() - started) * 1000)


def handler(context=None):
    run_started = time.monotonic()
    accounts = load_accounts()
    active = [account for account in accounts if account["enabled"]]
    disabled = len(accounts) - len(active)
    emit_run_start("森空岛", len(accounts), len(active), disabled)

    succeeded = failed = skipped = challenges = unknown = attempted = 0
    for account in active:
        if not account["games"]:
            skipped += 1
            emit_account_result(
                "森空岛", account, "未选择任何签到游戏，未发送请求。", "skipped"
            )
            continue

        attempted += 1
        status, message, game_results, duration_ms = start(account)
        emit_account_result(
            "森空岛", account, message, status,
            game_results=game_results, duration_ms=duration_ms,
        )
        if status == "success":
            succeeded += 1
        elif status == "failed":
            failed += 1
        elif status == "challenge":
            challenges += 1
        else:
            unknown += 1

    emit_run_summary(
        "森空岛", len(accounts), succeeded, failed, skipped,
        challenge=challenges, disabled=disabled, unknown=unknown,
        attempted=attempted,
        duration_ms=int((time.monotonic() - run_started) * 1000),
    )
    if attempted and failed == attempted:
        raise RuntimeError("所有实际执行的森空岛账号均签到失败")
