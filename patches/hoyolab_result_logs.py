"""HoYoLAB account/game log normalization with lossless raw output."""
import csv
import os
import re

from checkin_logging import emit_account_result, emit_run_summary, redact_sensitive_text
from account_csv_schema import read_account_rows, parse_enabled

GAME_CATALOG = {
    "genshin": ("原神", "Genshin Impact", "genshin"),
    "honkai2": ("崩坏学园2", "崩坏2", "Honkai 2", "Honkai Impact 2"),
    "honkai3rd": ("崩坏3rd", "崩坏3", "Honkai 3rd", "Honkai Impact 3"),
    "tears_of_themis": ("未定事件簿", "Tears of Themis"),
    "honkai_sr": ("崩坏：星穹铁道", "崩坏:星穹铁道", "星穹铁道", "Honkai: Star Rail", "Honkai Star Rail"),
    "zzz": ("绝区零", "Zenless Zone Zero", "ZZZ"),
}
REWARD_MARKERS = ("今天获得的奖励", "今日获得的奖励", "获得的奖励", "领取奖励成功", "奖励领取成功")
SUCCESS_MARKERS = ("签到成功", "今天已经签到过", "今日已签到", "已经签到", "已完成签到")
FAILURE_MARKERS = ("签到失败", "失败了", "失败", "执行异常", "请求失败", "网络超时", "错误", "error", "failed", "timeout")
CHALLENGE_MARKERS = ("需要验证", "验证码", "captcha", "challenge")
CONTEXT_RE = re.compile(r"^\[账号上下文\]\[account_id=([^\]]+)\]")
FINISH_RE = re.compile(r"^\[账号执行结束\]\[account_id=([^\]]+)\]")
DURATION_RE = re.compile(r"\[duration_ms=(\d+)\]")
GAME_LOG_RE = re.compile(r"^\[签到结果\]\[account_id=([^\]]+)\]\[game=([^\]]+)\]\s*(.*)")


def _contains_alias(line, alias):
    if alias.isascii() and alias.replace(" ", "").isalnum():
        return re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", line, re.I) is not None
    return alias.casefold() in line.casefold()


def _game_in_line(line):
    matches = [(len(alias), key) for key, aliases in GAME_CATALOG.items()
               for alias in aliases if _contains_alias(line, alias)]
    return max(matches)[1] if matches else ""


def load_account_metadata(csv_path=None):
    """Read validated, non-secret account metadata for log attribution and summaries."""
    if csv_path is None:
        csv_path = os.path.join(os.path.dirname(__file__), "config", "accounts.csv")
    result = {}
    rows = read_account_rows(csv_path, "hoyolab")
    for line, row in enumerate(rows, start=2):
        account_id = row["account_id"]
        if not account_id:
            continue
        games = {item.strip() for item in row["games"].split("|") if item.strip()}
        result[account_id] = {
            "games": games,
            "enabled": parse_enabled(row["enabled"], "HoYoLAB", line),
            "name": row["name"],
            "user_id": row["user_id"],
            # Kept only in memory so the shared logger can redact exact secrets.
            "credential": row["credential"],
            "stoken": row["stoken"],
            "cookie": row["credential"],
        }
    return result


def load_account_games(csv_path=None):
    """Backward-compatible view of selected game keys."""
    return {key: value["games"] for key, value in load_account_metadata(csv_path).items()}


def format_checkin_result_logs(message, account_games=None):
    """Normalize legacy text into stable account_id/game-key tagged lines."""
    account_games = account_games or {}
    blocks, account_id, lines = [], "", []

    def flush():
        if account_id:
            blocks.append((account_id, list(lines)))

    for raw in str(message or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        context = CONTEXT_RE.search(line)
        if context:
            flush()
            account_id, lines = context.group(1).strip(), []
            continue
        if FINISH_RE.search(line):
            flush()
            account_id, lines = "", []
            continue
        if account_id:
            lines.append(line)
    flush()

    output = []
    for account_id, block in blocks:
        selected = set(account_games.get(account_id, set()))
        detected = {_game_in_line(line) for line in block}
        detected.discard("")
        current_game, pending_rewards, emitted = "", [], []

        for line in block:
            game_key = _game_in_line(line)
            if game_key:
                current_game = game_key
                emitted.append((game_key, line))
            elif not current_game and any(marker in line for marker in REWARD_MARKERS):
                pending_rewards.append(line)
            else:
                emitted.append((current_game, line))

        # Prefer an explicit game section. Use the single selected game only
        # when the raw block contains no game identity at all.
        if len(detected) == 1 and (not selected or detected.issubset(selected)):
            candidates = detected
        elif not detected and len(selected) == 1:
            candidates = selected
        else:
            candidates = set()
        reward_game = next(iter(candidates)) if len(candidates) == 1 else ""
        emitted = [
            (reward_game if not game and any(marker in line for marker in REWARD_MARKERS) else game, line)
            for game, line in emitted
        ]
        emitted.extend((reward_game, line) for line in pending_rewards)

        for game_key, line in emitted:
            prefix = "[签到结果][account_id=%s]" % account_id
            prefix += "[game=%s]" % game_key if game_key else "[其他]"
            output.append("%s %s" % (prefix, line))
    return output


def _classify_game_status(lines, selected_games, game_key, account_status, detected_games=None):
    text = "\n".join(lines).casefold()
    if any(marker.casefold() in text for marker in CHALLENGE_MARKERS):
        return "challenge"
    if any(marker.casefold() in text for marker in FAILURE_MARKERS):
        return "failed"
    if any(marker.casefold() in text for marker in SUCCESS_MARKERS + REWARD_MARKERS):
        return "success"
    # A platform's account result is safe to apply only when this account selected
    # exactly one game. Never spread a multi-game aggregate status across games.
    if len(selected_games) == 1 and game_key in selected_games and not detected_games:
        return account_status
    return "unknown"


def _status_from_finish(raw_line):
    match = re.search(r"\[status=([^\]]+)\]", raw_line)
    code = match.group(1) if match else "unknown"
    return {"0": "success", "1": "failed", "2": "failed", "3": "challenge",
            "skipped": "skipped"}.get(code, "unknown")


def emit_checkin_result_logs(message, csv_path=None):
    """Emit raw account blocks plus normalized game results and one truthful summary."""
    try:
        metadata = load_account_metadata(csv_path)
        metadata_error = ""
    except (OSError, csv.Error, ValueError) as exc:
        metadata = {}
        metadata_error = "%s: %s" % (type(exc).__name__, exc)

    account_blocks = []
    account = None
    raw_lines = []
    status = "unknown"
    duration_ms = None

    def flush():
        if account is not None:
            account_blocks.append((dict(account), "\n".join(raw_lines), status, duration_ms))

    for raw_line in str(message or "").splitlines():
        context = CONTEXT_RE.search(raw_line)
        if context:
            flush()
            user_match = re.search(r"\[user_id=([^\]]*)\]", raw_line)
            name_match = re.search(r"\[name=([^\]]*)\]", raw_line)
            account_id = context.group(1).strip()
            account = {
                "account_id": account_id,
                "platformUserId": user_match.group(1) if user_match else metadata.get(account_id, {}).get("user_id", ""),
                "name": name_match.group(1) if name_match else metadata.get(account_id, {}).get("name", account_id),
                "credential": metadata.get(account_id, {}).get("credential", ""),
                "stoken": metadata.get(account_id, {}).get("stoken", ""),
                "cookie": metadata.get(account_id, {}).get("cookie", ""),
            }
            raw_lines = []
            status = "unknown"
            duration_ms = None
            continue
        if FINISH_RE.search(raw_line):
            status = _status_from_finish(raw_line)
            duration_match = DURATION_RE.search(raw_line)
            duration_ms = int(duration_match.group(1)) if duration_match else None
            flush()
            account = None
            raw_lines = []
            status = "unknown"
            duration_ms = None
            continue
        if account is not None:
            raw_lines.append(raw_line)
    flush()

    total = max(len(metadata), len(account_blocks))
    disabled = sum(1 for item in metadata.values() if not item["enabled"])
    normalized = format_checkin_result_logs(message, {
        key: value["games"] for key, value in metadata.items()
    })
    grouped = {}
    for line in normalized:
        match = GAME_LOG_RE.match(line)
        if match:
            grouped.setdefault((match.group(1), match.group(2)), []).append(match.group(3))

    counts = {"success": 0, "failed": 0, "skipped": 0, "challenge": 0, "unknown": 0}
    total_duration_ms = 0
    duration_count = 0
    for account, raw_result, account_status, duration_ms in account_blocks:
        account_id = account["account_id"]
        selected = metadata.get(account_id, {}).get("games", set())
        raw_game_identities = {_game_in_line(line) for line in raw_result.splitlines()}
        raw_game_identities.discard("")
        game_results = []
        for game_key in sorted(selected):
            lines = grouped.get((account_id, game_key), [])
            game_status = _classify_game_status(
                lines, selected, game_key, account_status, raw_game_identities
            )
            game_results.append({
                "game": game_key,
                "status": game_status,
                "message": " | ".join(lines) if lines else "没有找到可归属此游戏的签到日志",
            })
        emit_account_result(
            "HoYoLAB", account, raw_result, account_status,
            game_results=game_results, duration_ms=duration_ms,
        )
        if duration_ms is not None:
            total_duration_ms += duration_ms
            duration_count += 1
        counts[account_status if account_status in counts else "unknown"] += 1

    if metadata_error:
        print("[日志诊断][平台=HoYoLAB] 无法读取账号 CSV 元数据：%s" % metadata_error, flush=True)
    if not account_blocks and message:
        print("[运行诊断][平台=HoYoLAB] %s" % redact_sensitive_text(str(message).strip()), flush=True)

    emit_run_summary(
        "HoYoLAB", total,
        counts["success"], counts["failed"], counts["skipped"],
        challenge=counts["challenge"], disabled=disabled,
        unknown=counts["unknown"], attempted=sum(counts[key] for key in ("success", "failed", "challenge", "unknown")),
        duration_ms=total_duration_ms if duration_count else None,
    )
