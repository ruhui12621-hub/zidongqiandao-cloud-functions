import csv
import importlib
import io
import os
import sys
import tempfile
import types
import unittest
from contextlib import redirect_stdout

from account_csv_schema import FIELDS


class HoYoLABMultiAccountRunnerTests(unittest.TestCase):
    def setUp(self):
        import copy
        self.old_modules = {name: sys.modules.get(name) for name in ("config", "main", "accounts_csv")}
        self.old_path = list(sys.path)
        self.base = {
            "enable": True,
            "account": {"cookie": "", "stuid": "", "stoken": "", "mid": ""},
            "games": {
                "cn": {"enable": False, "genshin": {"checkin": False}, "zzz": {"checkin": False}},
                "os": {"enable": False, "cookie": "", "genshin": {"checkin": False}, "zzz": {"checkin": False}},
            },
            "cloud_games": {"cn": {"enable": True}, "os": {"enable": True}},
            "mihoyobbs": {"enable": True},
            "web_activity": {"enable": True},
        }
        config = types.ModuleType("config")
        config.config = copy.deepcopy(self.base)
        config.serverless = False
        config.load_config = lambda: None
        config.copy_config = lambda: copy.deepcopy(self.base)
        main = types.ModuleType("main")
        self.seen = []

        def run_main():
            config.load_config()
            current = copy.deepcopy(config.config)
            self.seen.append(current)
            if current["account"]["cookie"] == "cookie-a":
                raise RuntimeError("simulated account-a failure")
            return 0, "account-b success"

        main.main = run_main
        sys.modules["config"] = config
        sys.modules["main"] = main
        sys.modules.pop("accounts_csv", None)
        hoyolab_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "runtime", "hoyolab"))
        sys.path.insert(0, hoyolab_path)
        import accounts_csv
        self.runner = importlib.reload(accounts_csv)
        self.temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(self.temp.name) and os.unlink(self.temp.name))
        self.runner.CSV_PATH = self.temp.name

    def tearDown(self):
        sys.path[:] = self.old_path
        for name, module in self.old_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def write_rows(self):
        writer = csv.DictWriter(self.temp, fieldnames=FIELDS)
        writer.writeheader()
        rows = [
            {
                "account_id": "account-a", "platform": "hoyolab", "server": "cn",
                "name": "A", "user_id": "uid-a", "credential": "cookie-a",
                "stuid": "stuid-a", "stoken": "stoken-a", "mid": "mid-a",
                "games": "genshin", "enabled": "true",
                "device_manufacturer": "Google", "device_model": "Pixel 9", "android_version": "15",
            },
            {
                "account_id": "account-b", "platform": "hoyolab", "server": "os",
                "name": "B", "user_id": "uid-b", "credential": "cookie-b",
                "games": "zzz", "enabled": "true",
                "device_manufacturer": "Samsung", "device_model": "SM-S9380", "android_version": "16",
            },
        ]
        writer.writerows([{field: row.get(field, "") for field in FIELDS} for row in rows])
        self.temp.flush()


    def test_skipped_account_does_not_mask_all_hoyolab_attempts_failing(self):
        self.write_rows()
        # The first enabled account fails; the second is enabled but has no selected game.
        rows = []
        with open(self.temp.name, "r", encoding="utf-8", newline="") as source:
            rows = list(csv.DictReader(source))
        rows[1]["games"] = ""
        with open(self.temp.name, "w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)

        status, message = self.runner.run_accounts()
        self.assertEqual(status, 1)
        self.assertIn("未选择任何签到游戏", message)
        self.assertEqual(len(self.seen), 1)

    def test_two_accounts_are_isolated_and_failure_does_not_stop_next_account(self):
        self.write_rows()
        status, message = self.runner.run_accounts()
        self.assertEqual(len(self.seen), 2)
        self.assertEqual(status, 2)
        first, second = self.seen
        self.assertEqual(first["account"]["cookie"], "cookie-a")
        self.assertTrue(first["games"]["cn"]["enable"])
        self.assertTrue(first["games"]["cn"]["genshin"]["checkin"])
        self.assertFalse(first["games"]["os"]["enable"])
        self.assertFalse(first["mihoyobbs"]["enable"])
        self.assertFalse(first["web_activity"]["enable"])
        self.assertEqual(first["device"]["model"], "Pixel 9")
        self.assertFalse(second["games"]["cn"]["enable"])
        self.assertTrue(second["games"]["os"]["enable"])
        self.assertEqual(second["games"]["os"]["cookie"], "cookie-b")
        self.assertTrue(second["games"]["os"]["zzz"]["checkin"])
        self.assertFalse(second["games"]["os"]["genshin"]["checkin"])
        self.assertEqual(second["device"]["model"], "SM-S9380")
        self.assertIn("account-b success", message)
        self.assertIn("account-a", message)


class SklandMultiAccountRunnerTests(unittest.TestCase):
    def setUp(self):
        self.old_skyland = sys.modules.get("skyland")
        self.old_entry = sys.modules.pop("skland_entry", None)
        self.calls = []
        self.skyland = types.ModuleType("skyland")
        self.skyland.header = {"User-Agent": "Mozilla/5.0 (Linux; Android 12; CSV_DEVICE_REQUIRED)"}
        self.skyland.header_login = {"User-Agent": "Mozilla/5.0 (Linux; Android 12; CSV_DEVICE_REQUIRED)"}

        def get_cred_by_token(token):
            self.calls.append(("cred", token, self.skyland.header_login["User-Agent"]))
            return {"token": token, "cred": "cred-" + token}

        def do_sign(cred, enabled_games=None):
            self.calls.append(("sign", cred["token"], set(enabled_games or ()),
                               self.skyland.header["User-Agent"]))
            return True, ["签到成功：" + cred["token"]]

        self.skyland.get_cred_by_token = get_cred_by_token
        self.skyland.do_sign = do_sign
        sys.modules["skyland"] = self.skyland
        import skland_entry
        self.entry = importlib.reload(skland_entry)
        self.temp = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(self.temp.name) and os.unlink(self.temp.name))
        self.entry.csv_config_path = self.temp.name

    def tearDown(self):
        sys.modules.pop("skland_entry", None)
        if self.old_entry is not None:
            sys.modules["skland_entry"] = self.old_entry
        if self.old_skyland is None:
            sys.modules.pop("skyland", None)
        else:
            sys.modules["skyland"] = self.old_skyland

    def write_rows(self, rows):
        writer = csv.DictWriter(self.temp, fieldnames=FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in FIELDS})
        self.temp.flush()

    def row(self, account_id, token, model, games="arknights"):
        return {
            "account_id": account_id, "platform": "skland", "server": "",
            "name": account_id, "user_id": "uid-" + account_id,
            "credential": token, "games": games, "enabled": "true",
            "device_manufacturer": "Google", "device_model": model,
            "android_version": "15",
        }

    def test_two_accounts_run_sequentially_with_isolated_games_and_devices(self):
        self.write_rows([
            self.row("a", "token-a", "Pixel 9", "arknights"),
            self.row("b", "token-b", "Pixel 10", "endfield"),
        ])
        output = io.StringIO()
        with redirect_stdout(output):
            self.entry.handler()
        sign_calls = [call for call in self.calls if call[0] == "sign"]
        self.assertEqual([call[1] for call in sign_calls], ["token-a", "token-b"])
        self.assertEqual(sign_calls[0][2], {"arknights"})
        self.assertEqual(sign_calls[1][2], {"endfield"})
        self.assertIn("Pixel 9", sign_calls[0][3])
        self.assertNotIn("Pixel 10", sign_calls[0][3])
        self.assertIn("Pixel 10", sign_calls[1][3])
        self.assertNotIn("Pixel 9", sign_calls[1][3])
        self.assertIn("account_id=a", output.getvalue())
        self.assertIn("account_id=b", output.getvalue())
        self.assertNotIn("token-a", output.getvalue())
        self.assertNotIn("token-b", output.getvalue())
        self.assertIn("CSV_DEVICE_REQUIRED", self.skyland.header["User-Agent"])

    def test_invalid_enabled_value_fails_closed(self):
        self.write_rows([self.row("a", "token-a", "Pixel 9") | {"enabled": "treu"}])
        with self.assertRaisesRegex(ValueError, "enabled"):
            self.entry.load_accounts()

    def test_empty_game_selection_is_skipped_without_network_requests(self):
        self.write_rows([self.row("a", "token-a", "Pixel 9", "")])
        output = io.StringIO()
        with redirect_stdout(output):
            self.entry.handler()
        self.assertEqual(self.calls, [])
        self.assertIn("未选择任何签到游戏", output.getvalue())

    def test_failed_account_does_not_prevent_later_account(self):
        self.write_rows([
            self.row("a", "token-a", "Pixel 9", "arknights"),
            self.row("b", "token-b", "Pixel 10", "endfield"),
        ])
        original = self.skyland.do_sign

        def fail_first(cred, enabled_games=None):
            if cred["token"] == "token-a":
                self.calls.append(("sign", "token-a", set(enabled_games or ()),
                                   self.skyland.header["User-Agent"]))
                raise RuntimeError("account-a simulated failure")
            return original(cred, enabled_games)

        self.skyland.do_sign = fail_first
        output = io.StringIO()
        with redirect_stdout(output):
            self.entry.handler()
        sign_calls = [call for call in self.calls if call[0] == "sign"]
        self.assertEqual([call[1] for call in sign_calls], ["token-a", "token-b"])
        self.assertIn("account_id=b", output.getvalue())

    def test_skipped_accounts_do_not_mask_all_executed_accounts_failing(self):
        self.write_rows([
            self.row("skip", "token-skip", "Pixel 8", ""),
            self.row("fail", "token-fail", "Pixel 9", "arknights"),
        ])
        def always_fail(cred, enabled_games=None):
            self.calls.append(("sign", cred["token"], set(enabled_games or ()),
                               self.skyland.header["User-Agent"]))
            return False, ["签到失败"]

        self.skyland.do_sign = always_fail
        with self.assertRaisesRegex(RuntimeError, "所有实际执行"):
            self.entry.handler()
        self.assertEqual([call[1] for call in self.calls if call[0] == "sign"], ["token-fail"])


    def test_skland_game_results_are_attributed_only_to_matching_games(self):
        self.skyland.do_sign = lambda cred, enabled_games=None: (
            False, ["明日方舟签到成功", "[终末地]角色签到失败了"]
        )
        status, message, game_results, duration_ms = self.entry.start({
            "account_id": "a", "platformUserId": "uid-a", "name": "A",
            "token": "token-a", "games": ["arknights", "endfield"],
            "device_manufacturer": "Google", "device_model": "Pixel 9",
            "android_version": "15",
        })
        self.assertEqual(status, "failed")
        by_game = {item["game"]: item["status"] for item in game_results}
        self.assertEqual(by_game["arknights"], "success")
        self.assertEqual(by_game["endfield"], "failed")
        self.assertGreaterEqual(duration_ms, 0)


    def test_skland_single_game_fallback_does_not_override_conflicting_game_name(self):
        self.skyland.do_sign = lambda cred, enabled_games=None: (
            True, ["终末地角色签到成功"]
        )
        status, message, game_results, duration_ms = self.entry.start({
            "account_id": "a", "platformUserId": "uid-a", "name": "A",
            "token": "token-a", "games": ["arknights"],
            "device_manufacturer": "Google", "device_model": "Pixel 9",
            "android_version": "15",
        })
        self.assertEqual(status, "success")
        self.assertEqual(game_results[0]["status"], "unknown")

    def test_false_success_from_platform_is_reported_as_failure(self):
        self.skyland.do_sign = lambda cred, enabled_games=None: (True, ["角色签到失败了"])
        result = self.entry.start({
            "account_id": "a", "platformUserId": "uid-a", "name": "A",
            "token": "token-a", "games": ["arknights"],
            "device_manufacturer": "Google", "device_model": "Pixel 9",
            "android_version": "15",
        })
        self.assertEqual(result[0], "failed")
        self.assertIn("签到失败", result[1])
        self.assertEqual(result[2][0]["status"], "failed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
