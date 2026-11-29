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
from hoyolab_result_logs import emit_checkin_result_logs


def main_handler(event: dict, context: dict):
    config.serverless = True
    try:
        status_code, push_message = accounts_csv.run_accounts(context=context)
    except Exception as exc:
        status_code = 1
        push_message = "CSV 账号配置或执行失败：%s: %s" % (type(exc).__name__, exc)
        print(push_message, flush=True)
    emit_checkin_result_logs(push_message)
    push.push(status_code, push_message)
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
        for shared_name in ("account_csv_schema.py", "device_request_context.py"):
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
    # The previous fixed Samsung model is not a fallback; the runtime must supply CSV identity.
    skyland_source = skyland_source.replace("SM-A5560", "CSV_DEVICE_REQUIRED")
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
