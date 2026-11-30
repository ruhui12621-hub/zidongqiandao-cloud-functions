import os
import tempfile
import unittest
from types import SimpleNamespace

from account_csv_schema import FIELDS, LEGACY_FIELDS, read_account_rows, validate_device_identity, parse_enabled, parse_game_selection, validate_unique_account_fields
from device_request_context import account_device_context, platform_user_agent_context, _decorate
from checkin_logging import redact_sensitive_text, message_status, format_account_context


class SharedAccountSchemaTests(unittest.TestCase):
    def _write(self, header):
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        handle.write(",".join(header) + "\n")
        handle.write(",".join(["id-1", "hoyolab", "os", "test", "uid", "cookie", "", "", "", "zzz", "true", ""] +
                              ([""] * (len(header) - 12))) + "\n")
        handle.close()
        return handle.name

    def test_current_schema_is_accepted(self):
        row = read_account_rows(self._write(FIELDS), "hoyolab")[0]
        self.assertEqual(row["account_id"], "id-1")
        self.assertIn("device_model", row)

    def test_legacy_csv_is_migrated_with_empty_device_fields(self):
        row = read_account_rows(self._write(LEGACY_FIELDS), "hoyolab")[0]
        self.assertEqual(row["device_model"], "")

    def test_yaml_or_json_is_not_an_account_source(self):
        path = self._write(("accounts", "cookie"))
        with self.assertRaises(ValueError):
            read_account_rows(path, "hoyolab")


    def test_shared_duplicate_account_validation_respects_platform_scope(self):
        rows = [
            {"account_id": "cn-a", "credential": "cookie-a", "server": "cn", "user_id": "same"},
            {"account_id": "os-a", "credential": "cookie-b", "server": "os", "user_id": "same"},
        ]
        validate_unique_account_fields(rows, "HoYoLAB", user_id_scope="server")
        with self.assertRaisesRegex(ValueError, "重复凭据"):
            validate_unique_account_fields(rows + [
                {"account_id": "os-b", "credential": "cookie-b", "server": "os", "user_id": "other"}
            ], "HoYoLAB", user_id_scope="server")
        with self.assertRaisesRegex(ValueError, "重复 user_id"):
            validate_unique_account_fields(rows, "森空岛")

    def test_device_identity_requires_model_manufacturer_and_android_version(self):
        with self.assertRaisesRegex(ValueError, "device_model"):
            validate_device_identity({
                "device_manufacturer": "Google",
                "device_model": "",
                "android_version": "15",
            }, "HoYoLAB")

    def test_device_identity_is_taken_from_csv_without_fallback(self):
        identity = validate_device_identity({
            "device_manufacturer": "Google",
            "device_model": "Pixel 9 Pro",
            "android_version": "15",
        }, "HoYoLAB")
        self.assertEqual(identity["device_model"], "Pixel 9 Pro")


    def test_optional_device_metadata_rejects_control_characters(self):
        with self.assertRaisesRegex(ValueError, "device_code"):
            validate_device_identity({
                "device_manufacturer": "Google",
                "device_model": "Pixel 9",
                "android_version": "15",
                "device_code": "code\nInjected: yes",
            }, "HoYoLAB")

    def test_enabled_value_is_strict_and_never_silently_disables(self):
        self.assertTrue(parse_enabled("true", "HoYoLAB", 2))
        self.assertFalse(parse_enabled("0", "HoYoLAB", 3))
        with self.assertRaisesRegex(ValueError, "enabled"):
            parse_enabled("treu", "HoYoLAB", 4)

    def test_game_selection_is_shared_and_rejects_unknown_or_duplicate_keys(self):
        self.assertEqual(parse_game_selection("zzz|genshin", {"zzz", "genshin"}, "HoYoLAB"), {"zzz", "genshin"})
        with self.assertRaisesRegex(ValueError, "不支持"):
            parse_game_selection("zzz|unknown", {"zzz"}, "HoYoLAB", 2)
        with self.assertRaisesRegex(ValueError, "重复"):
            parse_game_selection("zzz|zzz", {"zzz"}, "HoYoLAB", 2)


class DeviceRequestContextTests(unittest.TestCase):
    def test_device_is_scoped_and_appended_to_existing_user_agent(self):
        original = {"User-Agent": "ExistingClient/1.0"}
        self.assertEqual(_decorate(original), original)
        row = {
            "device_manufacturer": "Google",
            "device_model": "Pixel 9",
            "device_code": "tokay",
            "android_version": "15",
        }
        with account_device_context(row):
            result = _decorate(original)
            self.assertEqual(result["User-Agent"], "ExistingClient/1.0 Device/Google Pixel 9 Android/15")
            self.assertEqual(result["X-Device-Model"], "Pixel 9")
            self.assertEqual(result["X-Device-Manufacturer"], "Google")
        self.assertEqual(_decorate(original), original)

    def test_missing_model_rejects_account_before_request(self):
        with self.assertRaisesRegex(ValueError, "device_model"):
            with account_device_context({
                "device_manufacturer": "Google",
                "device_model": "",
                "android_version": "15",
            }):
                _decorate({"User-Agent": "Existing/1"})

    def test_hoyolab_request_replaces_baked_in_android_model(self):
        row = {
            "device_manufacturer": "Google",
            "device_model": "Pixel 9 Pro",
            "android_version": "15",
        }
        base = {"User-Agent": "Mozilla/5.0 (Linux; Android 12; SM-A5560 Build/V417IR; wv)"}
        with account_device_context(row):
            result = _decorate(base)
        self.assertIn("Android 15; Pixel 9 Pro Build/", result["User-Agent"])
        self.assertNotIn("SM-A5560", result["User-Agent"])

    def test_hoyolab_request_replaces_unspecified_device_placeholder(self):
        row = {
            "device_manufacturer": "Google",
            "device_model": "Pixel 9 Pro",
            "android_version": "15",
        }
        base = {"User-Agent": "Mozilla/5.0 (Linux; Android 12; Unspecified Device) AppleWebKit"}
        with account_device_context(row):
            result = _decorate(base)
        self.assertIn("Android 15; Pixel 9 Pro)", result["User-Agent"])
        self.assertNotIn("Unspecified Device", result["User-Agent"])


    def test_sequential_accounts_receive_only_their_own_device_identity(self):
        original = {"User-Agent": "ExistingClient/1.0"}
        first = {"device_manufacturer": "Google", "device_model": "Pixel 9", "android_version": "15"}
        second = {"device_manufacturer": "Samsung", "device_model": "SM-S9380", "android_version": "16"}
        with account_device_context(first):
            first_headers = _decorate(original)
        with account_device_context(second):
            second_headers = _decorate(original)
        self.assertIn("Pixel 9", first_headers["User-Agent"])
        self.assertNotIn("SM-S9380", first_headers["User-Agent"])
        self.assertIn("SM-S9380", second_headers["User-Agent"])
        self.assertNotIn("Pixel 9", second_headers["User-Agent"])
        self.assertEqual(original, {"User-Agent": "ExistingClient/1.0"})


    def test_platform_headers_are_restored_if_context_setup_raises(self):
        class BrokenDict(dict):
            def keys(self):
                raise RuntimeError("simulated header inspection failure")

        original = "Mozilla/5.0 (Linux; Android 12; CSV_DEVICE_REQUIRED)"
        module = SimpleNamespace(header={"User-Agent": original}, broken=BrokenDict())
        row = {
            "device_manufacturer": "Google",
            "device_model": "Pixel 9",
            "android_version": "15",
        }
        with self.assertRaisesRegex(RuntimeError, "inspection failure"):
            with platform_user_agent_context(module, row):
                pass
        self.assertEqual(module.header["User-Agent"], original)

    def test_shared_log_helpers_redact_secrets_and_classify_outcomes(self):
        value = redact_sensitive_text("Cookie=secret123 Authorization: Bearer abc.def Token=not-a-secret")
        self.assertNotIn("secret123", value)
        self.assertNotIn("abc.def", value)
        self.assertNotIn("not-a-secret", value)
        self.assertEqual(message_status("签到成功，获得奖励"), "success")
        self.assertEqual(message_status("角色签到失败了"), "failed")
        self.assertEqual(message_status("需要验证码"), "challenge")
        self.assertEqual(message_status("平台返回了一段未知文本"), "unknown")
        marker = format_account_context({
            "account_id": "id]inject",
            "user_id": "u-1",
            "name": "A]\n[账号结果]",
        })
        self.assertNotIn("\n", marker)
        self.assertNotIn("][账号结果]", marker)

    def test_signed_platform_headers_replace_the_hard_coded_android_model(self):
        base = "Mozilla/5.0 (Linux; Android 12; SM-A5560 Build/V417IR; wv) AppleWebKit/537.36"
        module = SimpleNamespace(
            header={"User-Agent": base},
            header_login={"User-Agent": base},
        )
        row = {"device_manufacturer": "Samsung", "device_model": "SM-S9380", "android_version": "16"}
        with platform_user_agent_context(module, row):
            expected = "Android 16; SM-S9380 Build/V417IR"
            self.assertIn(expected, module.header["User-Agent"])
            self.assertIn(expected, module.header_login["User-Agent"])
            self.assertNotIn("SM-A5560", module.header["User-Agent"])
        self.assertEqual(module.header["User-Agent"], base)
        self.assertEqual(module.header_login["User-Agent"], base)


if __name__ == "__main__":
    unittest.main()
