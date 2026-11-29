import os
import tempfile
import unittest

from account_csv_schema import FIELDS, LEGACY_FIELDS, read_account_rows
from device_request_context import account_device_context, _decorate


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

    def test_missing_model_does_not_change_request(self):
        with account_device_context({"device_model": ""}):
            self.assertEqual(_decorate({"User-Agent": "Existing/1"}), {"User-Agent": "Existing/1"})


if __name__ == "__main__":
    unittest.main()
