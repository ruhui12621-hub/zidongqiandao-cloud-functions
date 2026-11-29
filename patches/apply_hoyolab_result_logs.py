"""Install a shared, account-aware HoYoLAB result logger into the source bundle."""
from pathlib import Path
import re
import sys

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


def format_checkin_result_logs(message, account_games=None):
    """Return account/game-tagged lines, leaving ambiguous rewards unassigned."""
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
        emitted = [(reward_game if not game and any(marker in line for marker in REWARD_MARKERS) else game, line) for game, line in emitted]
        emitted.extend((reward_game, line) for line in pending_rewards)

        for game_key, line in emitted:
            prefix = "[签到结果]"
            if account_id:
                prefix += "[account_id=%s]" % account_id
            prefix += "[game=%s]" % game_key if game_key else "[其他]"
            output.append("%s %s" % (prefix, line))
    return output


RUNTIME_HELPER = r'''def _emit_checkin_result_logs(message):
    """Emit account/game-tagged lines for the unified Android result parser."""
    import csv
    import os
    import re

    catalog = {
        "genshin": ("原神", "Genshin Impact", "genshin"),
        "honkai2": ("崩坏学园2", "崩坏2", "Honkai 2", "Honkai Impact 2"),
        "honkai3rd": ("崩坏3rd", "崩坏3", "Honkai 3rd", "Honkai Impact 3"),
        "tears_of_themis": ("未定事件簿", "Tears of Themis"),
        "honkai_sr": ("崩坏：星穹铁道", "崩坏:星穹铁道", "星穹铁道", "Honkai: Star Rail", "Honkai Star Rail"),
        "zzz": ("绝区零", "Zenless Zone Zero", "ZZZ"),
    }

    def contains(line, alias):
        if alias.isascii() and alias.replace(" ", "").isalnum():
            return re.search(r"(?<![A-Za-z0-9])" + re.escape(alias) + r"(?![A-Za-z0-9])", line, re.I) is not None
        return alias.casefold() in line.casefold()

    def game_in_line(line):
        matches = [(len(alias), key) for key, aliases in catalog.items()
                   for alias in aliases if contains(line, alias)]
        return max(matches)[1] if matches else ""

    account_games = {}
    csv_path = os.path.join(os.path.dirname(__file__), "config", "accounts.csv")
    try:
        with open(csv_path, "r", encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                account_id = (row.get("account_id") or "").strip()
                games = {item.strip() for item in (row.get("games") or "").split("|") if item.strip()}
                if account_id:
                    account_games[account_id] = games
    except (OSError, ValueError):
        pass

    context_re = re.compile(r"\[账号上下文\]\[account_id=([^\]]+)\]")
    finish_re = re.compile(r"\[账号执行结束\]\[account_id=([^\]]+)\]")
    reward_markers = ("今天获得的奖励", "今日获得的奖励", "获得的奖励", "领取奖励成功", "奖励领取成功")
    blocks, account_id, lines = [], "", []

    def flush():
        if lines:
            blocks.append((account_id, list(lines)))

    for raw in str(message or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        context = context_re.search(line)
        if context:
            flush()
            account_id, lines = context.group(1).strip(), []
            continue
        if finish_re.search(line):
            flush()
            account_id, lines = "", []
            continue
        lines.append(line)
    flush()

    for account_id, block in blocks:
        selected = set(account_games.get(account_id, set()))
        detected = {game_in_line(line) for line in block}
        detected.discard("")
        current_game, pending_rewards, emitted = "", [], []
        for line in block:
            game_key = game_in_line(line)
            if game_key:
                current_game = game_key
                emitted.append((game_key, line))
            elif not current_game and any(marker in line for marker in reward_markers):
                pending_rewards.append(line)
            else:
                emitted.append((current_game, line))
        candidates = selected if len(selected) == 1 else detected if len(detected) == 1 else set()
        reward_game = next(iter(candidates)) if len(candidates) == 1 else ""
        emitted = [(reward_game if not game and any(marker in line for marker in reward_markers) else game, line) for game, line in emitted]
        emitted.extend((reward_game, line) for line in pending_rewards)
        for game_key, line in emitted:
            prefix = "[签到结果]"
            if account_id:
                prefix += "[account_id=%s]" % account_id
            prefix += "[game=%s]" % game_key if game_key else "[其他]"
            print("%s %s" % (prefix, line), flush=True)


'''


def apply(source_root):
    root = Path(source_root)
    entry = root / "index.py"
    if not entry.is_file():
        raise SystemExit("HoYoLAB index.py not found; refusing to patch result logging")
    source = entry.read_text(encoding="utf-8")
    marker = "def main_handler(event: dict, context: dict):"
    if "def _emit_checkin_result_logs(message):" in source:
        source, replaced = re.subn(
            r"(?ms)^def _emit_checkin_result_logs\\(message\\):.*?(?=^def main_handler\\()",
            RUNTIME_HELPER.rstrip() + "\\n\\n",
            source,
            count=1,
        )
        if replaced != 1:
            raise SystemExit("Existing HoYoLAB result logger could not be safely replaced")
    else:
        if marker not in source:
            raise SystemExit("HoYoLAB main_handler not found; refusing to patch result logging")
        source = source.replace(marker, RUNTIME_HELPER + marker, 1)
    call = "    _emit_checkin_result_logs(push_message)\n    push.push(status_code, push_message)"
    if call not in source:
        if "    push.push(status_code, push_message)" not in source:
            raise SystemExit("HoYoLAB main_handler result/push call not found; refusing to patch")
        source = source.replace("    push.push(status_code, push_message)", call, 1)
    entry.write_text(source, encoding="utf-8")
    if "_emit_checkin_result_logs(push_message)" not in source:
        raise SystemExit("HoYoLAB result logger verification failed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: apply_hoyolab_result_logs.py <hoyolab-source-root>")
    apply(sys.argv[1])
