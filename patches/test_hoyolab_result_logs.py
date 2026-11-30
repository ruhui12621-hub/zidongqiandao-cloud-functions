import unittest
import io
import csv
import os
import tempfile
from contextlib import redirect_stdout

from hoyolab_result_logs import format_checkin_result_logs, emit_checkin_result_logs
from account_csv_schema import FIELDS


class HoYoLABResultLogTests(unittest.TestCase):
    def test_real_overseas_zzz_log_and_reward_before_header(self):
        message = """[账号上下文][account_id=account-a][user_id=383528134][name=HoYoLAB账号1]
今天获得的奖励：3x「变频音擎电源」
海外版：绝区零：
当前只运行国际服/云游戏任务，跳过米游社登录与 Token 补齐
[账号执行结束][account_id=account-a][status=0]"""
        rows = format_checkin_result_logs(message, {"account-a": {"zzz"}})
        self.assertTrue(any("[account_id=account-a][game=zzz] 今天获得的奖励" in row for row in rows))
        self.assertTrue(any("[account_id=account-a][game=zzz] 海外版：绝区零：" in row for row in rows))

    def test_two_accounts_are_isolated(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
今天获得的奖励：奖励A
海外版：绝区零：
[账号执行结束][account_id=a][status=0]
[账号上下文][account_id=b][user_id=222][name=B]
今天获得的奖励：奖励B
海外版：原神：
[账号执行结束][account_id=b][status=0]"""
        rows = format_checkin_result_logs(message, {"a": {"zzz"}, "b": {"genshin"}})
        self.assertTrue(any("[account_id=a][game=zzz] 今天获得的奖励：奖励A" in row for row in rows))
        self.assertTrue(any("[account_id=b][game=genshin] 今天获得的奖励：奖励B" in row for row in rows))
        self.assertFalse(any("[account_id=a]" in row and "奖励B" in row for row in rows))
        self.assertFalse(any("[account_id=b]" in row and "奖励A" in row for row in rows))

    def test_multi_game_reward_uses_single_identified_game_section(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
今天获得的奖励：奖励A
海外版：绝区零：
[账号执行结束][account_id=a][status=0]"""
        rows = format_checkin_result_logs(message, {"a": {"zzz", "genshin"}})
        self.assertTrue(any("[account_id=a][game=zzz] 今天获得的奖励" in row for row in rows))


    def test_reward_is_not_assigned_to_single_selected_game_when_other_game_is_detected(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
今天获得的奖励：奖励A
海外版：原神：
[账号执行结束][account_id=a][status=0]"""
        rows = format_checkin_result_logs(message, {"a": {"zzz"}})
        self.assertTrue(any("[account_id=a][其他] 今天获得的奖励" in row for row in rows))
        self.assertFalse(any("[account_id=a][game=zzz] 今天获得的奖励" in row for row in rows))

    def test_ambiguous_reward_is_not_guessed(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
今天获得的奖励：奖励A
海外版：绝区零：
海外版：原神：
[账号执行结束][account_id=a][status=0]"""
        rows = format_checkin_result_logs(message, {"a": {"zzz", "genshin"}})
        self.assertTrue(any("[account_id=a][其他] 今天获得的奖励" in row for row in rows))

    def test_header_can_be_prefixed_by_runtime_text(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
2026-11-28 INFO 海外版：绝区零：
签到成功
[账号执行结束][account_id=a][status=0]"""
        rows = format_checkin_result_logs(message, {"a": {"zzz"}})
        self.assertTrue(any("[account_id=a][game=zzz] 2026-11-28 INFO 海外版" in row for row in rows))
        self.assertTrue(any("[account_id=a][game=zzz] 签到成功" in row for row in rows))


    def test_emitter_writes_game_status_and_counts_disabled_separately(self):
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow({
            "account_id": "account-a", "platform": "hoyolab", "server": "os",
            "name": "A", "user_id": "uid-a", "credential": "secret-a",
            "games": "zzz", "enabled": "true",
        })
        writer.writerow({
            "account_id": "account-b", "platform": "hoyolab", "server": "os",
            "name": "B", "user_id": "uid-b", "credential": "secret-b",
            "games": "genshin", "enabled": "false",
        })
        handle.close()

        message = """[账号上下文][account_id=account-a][user_id=uid-a][name=A]
今天获得的奖励：3x 音擎电源
海外版：绝区零：
[账号执行结束][account_id=account-a][status=0]"""
        output = io.StringIO()
        with redirect_stdout(output):
            emit_checkin_result_logs(message, handle.name)
        value = output.getvalue()
        self.assertIn("[签到结果][account_id=account-a][game=zzz][状态=成功]", value)
        self.assertIn("[运行汇总][平台=HoYoLAB][账号总数=2][成功=1][失败=0][跳过=0]", value)
        self.assertIn("[状态未知=0][禁用=1]", value)
        self.assertNotIn("secret-a", value)
        self.assertNotIn("secret-b", value)


    def test_single_game_status_fallback_is_blocked_by_conflicting_raw_game(self):
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow({
            "account_id": "account-a", "platform": "hoyolab", "server": "os",
            "name": "A", "user_id": "uid-a", "credential": "secret-a",
            "games": "zzz", "enabled": "true",
        })
        handle.close()

        message = """[账号上下文][account_id=account-a][user_id=uid-a][name=A]
今天获得的奖励：原神奖励
海外版：原神：
[账号执行结束][account_id=account-a][status=0]"""
        output = io.StringIO()
        with redirect_stdout(output):
            emit_checkin_result_logs(message, handle.name)
        value = output.getvalue()
        self.assertIn("[game=zzz][状态=状态未知]", value)

    def test_multi_game_status_is_not_guessed_from_account_aggregate(self):
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="", delete=False)
        self.addCleanup(lambda: os.path.exists(handle.name) and os.unlink(handle.name))
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow({
            "account_id": "account-a", "platform": "hoyolab", "server": "os",
            "name": "A", "user_id": "uid-a", "credential": "secret-a",
            "games": "zzz|genshin", "enabled": "true",
        })
        handle.close()

        message = """[账号上下文][account_id=account-a][user_id=uid-a][name=A]
海外版：绝区零：
今天获得的奖励：奖励A
[账号执行结束][account_id=account-a][status=0]"""
        output = io.StringIO()
        with redirect_stdout(output):
            emit_checkin_result_logs(message, handle.name)
        value = output.getvalue()
        self.assertIn("[game=zzz][状态=成功]", value)
        self.assertIn("[game=genshin][状态=状态未知]", value)

    def test_emitter_preserves_raw_return_and_reports_account_summary(self):
        message = """[账号上下文][account_id=a][user_id=111][name=A]
[原始接口返回] code=0 message=签到成功
海外版：绝区零：
[账号执行结束][account_id=a][status=0]
[账号上下文][account_id=b][user_id=222][name=B]
接口返回：网络超时
[账号执行结束][account_id=b][status=1]
[账号上下文][account_id=c][user_id=333][name=C]
未选择任何签到游戏，未发送请求。
[账号执行结束][account_id=c][status=skipped]"""
        output = io.StringIO()
        with redirect_stdout(output):
            emit_checkin_result_logs(message)
        value = output.getvalue()
        self.assertIn("[原始接口返回] code=0 message=签到成功", value)
        self.assertIn("[账号结果][平台=HoYoLAB][account_id=a][状态=成功]", value)
        self.assertIn("[账号结果][平台=HoYoLAB][account_id=b][状态=失败]", value)
        self.assertIn("[账号结果][平台=HoYoLAB][account_id=c][状态=跳过]", value)
        self.assertIn("[运行汇总][平台=HoYoLAB][账号总数=3][成功=1][失败=1][跳过=1]", value)


if __name__ == "__main__":
    unittest.main()
