# Zidong Qiandao Cloud Functions

本仓库保存自动签到 APK 使用的 HoYoLAB 与森空岛华为云函数源码及打包流程。

- `source-bundle.zip`：平台原始源码包，包含 `hoyolab/` 和 `skland/`。
- GitHub Actions 在 Linux 环境构建 `hoyolab.zip` 与 `skland.zip`。
- 每次成功推送到 `main` 后，Actions 自动发布包含两个 ZIP 的版本化 Release。
- 仓库只保存脱敏源码和空白配置；真实 Cookie、Stoken、森空岛 Token、推送凭据、密码及华为云 AK/SK 不得提交。

## 账号 CSV

HoYoLAB 和森空岛各自使用唯一的 `accounts.csv`，APK 负责读取、校验和更新。

统一表头：

```csv
account_id,platform,server,name,user_id,credential,stuid,stoken,mid,games,enabled,remark,device_manufacturer,device_model,device_code,android_version,android_sdk,device_fingerprint,app_install_id
```

- HoYoLAB 路径：`config/accounts.csv`；`platform=hoyolab`；`server=cn` 或 `os`。
- 森空岛路径：`code/accounts.csv`；`platform=skland`；`server` 留空。
- `credential` 是 HoYoLAB Cookie 或森空岛 Token；不得写入日志。
- `games` 使用竖线分隔的标准游戏键；`enabled` 只能是 `true/false/1/0`。
- 仍兼容旧版 12 列 CSV 表头，但这不代表旧设备字段可以直接执行：**启用账号必须提供 `device_manufacturer`、`device_model` 和 `android_version`**，否则会在发送请求前失败关闭。
- `device_code` 为可选字段；`android_sdk`、`device_fingerprint`、`app_install_id` 可随 CSV 保存。当前请求上下文只使用厂商、型号、Android 版本，以及存在时的 device code；不会把未使用字段伪装成请求参数。
- CSV 使用标准引号规则解析；不通过简单逗号切割行。文件超过 2 MB、超过 100 个账号、表头/行字段数错误、账号 ID 重复或游戏键无效时拒绝执行。
- 每个启用账号按顺序独立执行。一个账号失败不会阻止后续账号；禁用账号和未选择游戏的账号不会发送签到请求。
- 同一平台内重复凭据会被拒绝，避免误重复执行。

## 日志结构

两个平台共用 `runtime/common/checkin_logging.py`，统一状态名称、账号结果、运行汇总、耗时和敏感信息脱敏。

日志按以下层次输出：

1. `[运行开始]`：平台、CSV 账号总数、启用数、禁用数。
2. `[账号开始]`：账号 ID、平台用户 ID（如果 CSV 提供）、显示名称。
3. `[原始返回开始/结束]`：保留平台业务返回文本；已知 Cookie、Token、Authorization、密码等字段会脱敏。
4. `[签到结果]`：按账号和标准游戏键输出游戏级状态；不能可靠归属的内容不猜测。
5. `[账号结果]`：账号级成功、失败、跳过、需要验证或状态未知。
6. `[运行汇总]`：成功、失败、跳过、需验证、未知、禁用和实际执行数量；HoYoLAB 同时汇总各账号耗时。

游戏级状态与账号级状态分开。只有明确的游戏日志、奖励信息或单游戏账号的可靠回退依据才会赋予游戏状态；多游戏账号不会把一个账号的总状态错误套用到所有游戏。

## 开发与验证

GitHub Actions 会运行：
- HoYoLAB 原始结果与游戏归属解析测试；
- CSV 结构、设备身份和请求上下文测试；
- 两个平台的多账号隔离、失败继续执行、跳过与结果统计测试；
- 最终 ZIP 文件结构、入口、CSV-only 约束和 Python 编译检查。

云函数保持顺序执行，不引入额外云端服务、持久化数据库、IAM 权限或付费依赖。

## 开源许可

本仓库的原创程序代码采用 [BSD Zero Clause License（0BSD）](LICENSE)。欢迎用于任何用途，包括商业使用、修改和再发布，无需署名。

0BSD 授权覆盖本仓库原创的补丁、运行时辅助代码和构建脚本。[原始源码包](source-bundle.zip)中的 HoYoLAB 和森空岛上游代码保留 MIT 许可证，见包内的 `hoyolab/LICENSE` 和 `skland/LICENSE`。再分发包含上游代码的成品时须保留相应的许可和版权声明。
