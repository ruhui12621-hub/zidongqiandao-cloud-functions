#!/usr/bin/env python3
"""Install strict CSV-only account runners into FunctionGraph packages."""
from pathlib import Path
import ast
import re
import shutil
import sys

ROOT = Path(sys.argv[1])
HOYO = ROOT / "hoyolab"
SKLAND = ROOT / "skland"
REPO = Path(__file__).resolve().parents[1]


def replace_top_level_function(source, name, replacement):
    tree = ast.parse(source)
    matches = [node for node in tree.body
               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name]
    if len(matches) != 1:
        raise SystemExit("Expected one top-level %s function, found %d" % (name, len(matches)))
    node = matches[0]
    lines = source.splitlines(keepends=True)
    replacement = replacement.rstrip() + "\n\n"
    lines[node.lineno - 1:node.end_lineno] = [replacement]
    result = "".join(lines)
    ast.parse(result)
    return result


def patch_hoyolab_config():
    target = HOYO / "config.py"
    source = target.read_text(encoding="utf-8")
    source = source.replace("import yaml\n", "")
    source = re.sub(
        r"^path = .*?\n(?:if os\.getenv\(\"AutoMihoyoBBS_config_path\"\).*?\n)?"
        r"config_prefix = .*?\n(?:if config_prefix is None:.*?\n    config_prefix = \"\"\n)?"
        r"config_Path = .*?\n",
        'path = os.path.dirname(os.path.realpath(__file__)) + "/config"\n'
        'config_Path = os.path.join(path, "accounts.csv")\n',
        source,
        count=1,
        flags=re.M | re.S,
    )
    start = source.index("def load_config(")
    end = source.index("def clear_stoken(", start)
    replacement = '''def load_config(data=None):
    """Load one already-validated CSV account configuration in memory."""
    global config
    if data is None:
        raise RuntimeError("HoYoLAB 仅支持 accounts.csv；必须由 CSV 账号执行器选择账号")
    config = deepcopy(data)
    log.info("CSV 账号配置加载完毕")
    return config


def save_config(p_path=None, p_config=None):
    """FunctionGraph accounts are immutable during a run; never write YAML."""
    if serverless:
        log.info("云函数执行，CSV 账号数据只读，不写回配置")
        return None
    log.warning("当前版本仅支持 CSV 账号配置，不提供 YAML 文件写入")
    return None


'''
    source = source[:start] + replacement + source[end:]
    if "import yaml" in source or "yaml.load" in source or "yaml.dump" in source:
        raise SystemExit("HoYoLAB config.py still contains YAML configuration support")
    target.write_text(source, encoding="utf-8")


def patch_hoyolab():
    patch_hoyolab_config()
    target = HOYO / "index.py"
    target.write_text('''import accounts_csv
import config
import push
from hoyolab_result_logs import emit_checkin_result_logs, load_account_metadata
from checkin_logging import redact_sensitive_text


def main_handler(event: dict, context: dict):
    config.serverless = True
    try:
        status_code, push_message = accounts_csv.run_accounts(context=context)
    except Exception as exc:
        status_code = 1
        push_message = "CSV 账号配置或执行失败：%s: %s" % (type(exc).__name__, exc)
    emit_checkin_result_logs(push_message)
    try:
        metadata = load_account_metadata()
        secrets = [value for account in metadata.values()
                   for value in (account.get("credential"), account.get("stoken"), account.get("cookie"))
                   if value]
    except Exception:
        secrets = []
    push.push(status_code, redact_sensitive_text(push_message, secrets))
    print("HoYoLAB CSV 云函数执行完毕！", flush=True)
    return 0
''', encoding="utf-8")
    (HOYO / "hoyolab_result_logs.py").write_text(
        (REPO / "patches" / "hoyolab_result_logs.py").read_text(encoding="utf-8"),
        encoding="utf-8"
    )

    (HOYO / "accounts_csv.py").write_text(
        (REPO / "runtime" / "hoyolab" / "accounts_csv.py").read_text(encoding="utf-8"),
        encoding="utf-8"
    )
    for package in (HOYO, SKLAND):
        for shared_name in ("account_csv_schema.py", "device_request_context.py", "checkin_logging.py"):
            shutil.copyfile(REPO / "runtime" / "common" / shared_name, package / shared_name)
    for stale in (HOYO / "main_multi.py", HOYO / "config" / "config.yaml",
                  HOYO / "config" / "config.yaml.example"):
        stale.unlink(missing_ok=True)

    # Remove packaged fallback phone names; runtime replaces this neutral marker from accounts.csv.
    for path in HOYO.rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        content = content.replace("Unspecified Device", "CSV_DEVICE_REQUIRED")
        path.write_text(content, encoding="utf-8")

    requirements = HOYO / "requirements.txt"
    if requirements.exists():
        lines = [line for line in requirements.read_text(encoding="utf-8").splitlines()
                 if not line.strip().lower().startswith("pyyaml")]
        requirements.write_text("\n".join(lines) + "\n", encoding="utf-8")

    stale_refs = []
    for path in HOYO.rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        if re.search(r"import yaml|yaml\.(?:load|dump)|config\.yaml|main_multi", content):
            stale_refs.append(str(path.relative_to(HOYO)))
    if stale_refs:
        raise SystemExit("Legacy YAML/multi-user code remains: " + ", ".join(stale_refs))


def patch_skland():
    skyland_file = SKLAND / "skyland.py"
    skyland_source = skyland_file.read_text(encoding="utf-8")
    if "from checkin_logging import message_indicates_failure" not in skyland_source:
        tree = ast.parse(skyland_source)
        insert_after = 0
        if tree.body and isinstance(tree.body[0], ast.Expr) and isinstance(tree.body[0].value, ast.Constant) and isinstance(tree.body[0].value.value, str):
            insert_after = tree.body[0].end_lineno
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.module == "__future__":
                insert_after = max(insert_after, node.end_lineno)
        lines = skyland_source.splitlines(keepends=True)
        lines.insert(insert_after, "from checkin_logging import message_indicates_failure\n")
        skyland_source = "".join(lines)
    # The previous fixed Samsung model is not a fallback; the runtime must supply CSV identity.
    skyland_source = skyland_source.replace("SM-A5560", "CSV_DEVICE_REQUIRED")
    # Fail closed on binding-list authentication/API errors instead of treating them as an empty account.
    skyland_source = replace_top_level_function(skyland_source, "get_binding_list", '''def get_binding_list():
    response = requests.get(
        binding_url,
        headers=get_sign_header(binding_url, "get", None, http_local.header),
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("code") != 0:
        detail = payload.get("message", "响应格式无效") if isinstance(payload, dict) else "响应格式无效"
        raise RuntimeError("获取森空岛绑定角色失败：" + str(detail))
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("list"), list):
        raise RuntimeError("森空岛绑定角色响应缺少 data.list")
    characters = []
    for item in data["list"]:
        app_code = item.get("appCode")
        if app_code not in ("arknights", "endfield"):
            continue
        bindings = item.get("bindingList")
        if not isinstance(bindings, list):
            raise RuntimeError("森空岛 %s 绑定角色列表格式无效" % app_code)
        for binding in bindings:
            binding["appCode"] = app_code
        characters.extend(bindings)
    return characters''')
    # Isolate Endfield role failures so one malformed/network-failed role does not skip later roles.
    skyland_source = replace_top_level_function(skyland_source, "sign_for_endfield", '''def sign_for_endfield(data: dict):
    roles = data.get("roles") or []
    game_name = data.get("gameName") or "终末地"
    channel = data.get("channelName") or ""
    if not isinstance(roles, list) or not roles:
        return ["[%s] 未找到可签到角色，签到失败" % game_name]
    results = []
    for role in roles:
        nickname = (role or {}).get("nickname") or ""
        try:
            response = do_sign_for_endfield(role)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("code") != 0:
                detail = payload.get("message", "响应格式无效") if isinstance(payload, dict) else "响应格式无效"
                results.append("[%s]角色%s(%s)签到失败了！原因：%s" % (game_name, nickname, channel, detail))
                continue
            result_data = payload.get("data") or {}
            resource_map = result_data.get("resourceInfoMap") or {}
            awards = []
            for award in result_data.get("awardIds") or []:
                resource = resource_map.get(award.get("id"), {})
                awards.append("%s×%s" % (resource.get("name", "奖励"), resource.get("count", 1)))
            results.append("[%s]角色%s(%s)签到成功，获得了:%s" % (
                game_name, nickname, channel, ",".join(awards)))
        except Exception as exc:
            results.append("[%s]角色%s(%s)签到失败了！原因：%s: %s" % (
                game_name, nickname, channel, type(exc).__name__, exc))
            logging.exception("终末地角色 %s 签到失败", nickname)
    return results''')
    # Return real per-account status, keep processing other games after one game fails.
    skyland_source = replace_top_level_function(skyland_source, "do_sign", '''def do_sign(cred_resp, enabled_games=None):
    http_local.token = cred_resp["token"]
    http_local.header = header.copy()
    http_local.header["cred"] = cred_resp["cred"]
    characters = get_binding_list()
    if enabled_games is not None:
        enabled_games = set(enabled_games)
        characters = [item for item in characters if item.get("appCode") in enabled_games]
    if not characters:
        return False, ["没有找到所选游戏的可签到角色"]
    success = True
    logs_out = []
    for item in characters:
        app_code = item.get("appCode", "")
        try:
            if app_code == "arknights":
                messages = sign_for_arknights(item)
            elif app_code == "endfield":
                messages = sign_for_endfield(item)
            else:
                continue
            messages = [str(message) for message in (messages or [])]
            if not messages or any(message_indicates_failure(message) for message in messages):
                success = False
            logs_out.extend(messages)
        except Exception as exc:
            success = False
            logs_out.append("[%s] 签到执行异常：%s: %s" % (app_code, type(exc).__name__, exc))
            logging.exception("森空岛 %s 签到失败", app_code)
    return success, logs_out''')
    skyland_source = skyland_source.replace(
        "            os.remove(token_save_name)",
        "            # Per-account credentials live in accounts.csv; no shared token file exists."
    )
    tree = ast.parse(skyland_source)
    obsolete_functions = {
        "read", "save", "init_token", "input_for_token", "main",
        "login_by_phone_code", "login_by_password", "login_by_token",
        "parse_user_token", "get_token",
    }
    obsolete_names = {"token_save_name", "token_env", "add_account"}
    lines = skyland_source.splitlines(keepends=True)
    remove_ranges = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and (
            node.name in obsolete_functions or
            any(isinstance(child, ast.Name) and child.id in {"init_token", "token_save_name", "token_env"}
                for child in ast.walk(node))
        ):
            remove_ranges.append((node.lineno - 1, node.end_lineno))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id in obsolete_names for target in targets):
                remove_ranges.append((node.lineno - 1, node.end_lineno))
    for begin, finish in sorted(remove_ranges, reverse=True):
        del lines[begin:finish]
    skyland_source = "".join(lines)
    ast.parse(skyland_source, filename=str(skyland_file))
    if any(marker in skyland_source for marker in ("token_save_name", "token_env", "init_token", "input_for_token", "TOKEN.txt", "INPUT_HYPERGRYPH_TOKEN.txt")):
        raise SystemExit("Legacy Skland token-file account reader remains in skyland.py")
    skyland_file.write_text(skyland_source, encoding="utf-8")
    (SKLAND / "skland_entry.py").write_text(
        (REPO / "runtime" / "skland" / "skland_entry.py").read_text(encoding="utf-8"),
        encoding="utf-8"
    )
    for shared_name in ("account_csv_schema.py", "device_request_context.py"):
        shutil.copyfile(REPO / "runtime" / "common" / shared_name, SKLAND / shared_name)
    for stale in (SKLAND / "code" / "INPUT_HYPERGRYPH_ACCOUNTS.json",
                  SKLAND / "code" / "INPUT_HYPERGRYPH_TOKEN.txt",
                  SKLAND / "TOKEN.txt"):
        stale.unlink(missing_ok=True)
    stale_account_refs = []
    for path in SKLAND.rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        if re.search(r"INPUT_HYPERGRYPH_ACCOUNTS\.json|INPUT_HYPERGRYPH_TOKEN\.txt", content):
            stale_account_refs.append(str(path.relative_to(SKLAND)))
    if stale_account_refs:
        raise SystemExit("Legacy Skland JSON/token account readers remain: " + ", ".join(stale_account_refs))


patch_hoyolab()
patch_skland()
print("CSV-only account runners installed; HoYoLAB YAML fallback and legacy multi-user entry removed.")
