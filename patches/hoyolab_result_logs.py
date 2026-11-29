"""Shared HoYoLAB check-in log normalization for all games and accounts."""
import csv
import os
import re

from checkin_logging import emit_account_result, emit_run_summary

GAME_CATALOG = {
    "genshin": ("原神", "Genshin Impact", "genshin"),
    "honkai2": ("崩坏学园2", "崩坏2", "Honkai 2", "Honkai Impact 2"),
    "honkai3rd": ("崩坏3rd", "崩坏3", "Honkai 3rd", "Honkai Impact 3"),
    "tears_of_themis": ("未定事件簿", "Tears of Themis"),
    "honkai_sr": ("崩坏：星穹铁道", "崩坏:星穹铁道", "星穹铁道", "Honkai: Star Rail", "Honkai Star Rail"),
    "zzz": ("绝区零", "Zenless Zone Zero", "ZZZ"),
}
REWARD_MARKERS = ("今天获得的奖励", "今日获得的奖励", "获得的奖励", "领取奖励成功", "奖励领取成功")
CONTEXT_RE = re.compile(r"\[账号上下文\]\[account_id=([^\]]+)\]")
FINISH_RE = re.compile(r"\[账号执行结束\]\[account_id=([^\]]+)\]")


def _contains_alias(line, alias):
    if alias.isascii() and alias.replace(" ", "").isalnum():
        return re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", line, re.I) is not None
    return alias.casefold() in line.casefold()


def _game_in_line(line):
    matches = [(len(alias), key) for key, aliases in GAME_CATALOG.items()
               for alias in aliases if _contains_alias(line, alias)]
    return max(matches)[1] if matches else ""


def load_account_games(csv_path=None):
    """Read selected game keys from the same accounts.csv used by the runner."""
    if csv_path is None:
        csv_path = os.path.join(os.path.dirname(__file__), "config", "accounts.csv")
    result = {}
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                account_id = (row.get("account_id") or "").strip()
                games = {item.strip() for item in (row.get("games") or "").split("|") if item.strip()}
                if account_id:
                    result[account_id] = games
    except (OSError, ValueError):
        pass
    return result


def format_checkin_result_logs(message, account_games=None):
    """Normalize legacy output into stable account_id/game-key tagged log lines."""
    account_games = account_games or {}
    blocks, account_id, lines = [], "", []

    def flush():
        if lines:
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

        candidates = selected if len(selected) == 1 else detected if len(detected) == 1 else set()
        reward_game = next(iter(candidates)) if len(candidates) == 1 else ""
        emitted = [
            (reward_game if not game and any(marker in line for marker in REWARD_MARKERS) else game, line)
            for game, line in emitted
        ]
        emitted.extend((reward_game, line) for line in pending_rewards)

        for game_key, line in emitted:
            prefix = "[签到结果]"
            if account_id:
                prefix += "[account_id=%s]" % account_id
            prefix += "[game=%s]" % game_key if game_key else "[其他]"
            output.append("%s %s" % (prefix, line))
    return output


def emit_checkin_result_logs(message, csv_path=None):
    """Emit lossless account result blocks and a truthful run summary."""
    blocks = []
    account = None
    raw_lines = []
    status = "unknown"

    def flush():
        if account is not None:
            emit_account_result("HoYoLAB", account, "\\n".join(raw_lines), status)
            blocks.append(status)

    for raw_line in str(message or "").splitlines():
        context = CONTEXT_RE.search(raw_line)
        if context:
            flush()
            user_match = re.search(r"\\[user_id=([^\\]]*)\\]", raw_line)
            name_match = re.search(r"\\[name=([^\\]]*)\\]", raw_line)
            account = {
                "account_id": context.group(1).strip(),
                "platformUserId": user_match.group(1) if user_match else "",
                "name": name_match.group(1) if name_match else context.group(1).strip(),
            }
            raw_lines = []
            status = "unknown"
            continue
        if FINISH_RE.search(raw_line):
            status_match = re.search(r"\\[status=([^\\]]+)\\]", raw_line)
            code = status_match.group(1) if status_match else "unknown"
            status = {"0": "success", "1": "failed", "2": "failed", "3": "challenge", "skipped": "skipped"}.get(code, "unknown")
            flush()
            account = None
            raw_lines = []
            status = "unknown"
            continue
        if account is not None:
            raw_lines.append(raw_line)

    flush()
    emit_run_summary("HoYoLAB", len(blocks), blocks.count("success"), blocks.count("failed"),
                     blocks.count("skipped"), blocks.count("challenge"))
