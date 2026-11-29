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

    def test_false_success_from_platform_is_reported_as_failure(self):
        self.skyland.do_sign = lambda cred, enabled_games=None: (True, ["角色签到失败了"])
        result = self.entry.start({
            "account_id": "a", "platformUserId": "uid-a", "name": "A",
            "token": "token-a", "games": ["arknights"],
            "device_manufacturer": "Google", "device_model": "Pixel 9",
            "android_version": "15",
        })
        self.assertFalse(result[0])
        self.assertIn("签到失败", result[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
