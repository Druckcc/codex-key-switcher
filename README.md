# Codex Key Switcher（Codex 钥匙切换小条）

一个贴在 Codex 桌面应用窗口边上的小浮条，让你在 **账号订阅** 和 **多个 API 钥匙** 之间一键切换线路：

- 平时用自己的会员订阅；
- 做哪个项目，就切到哪个项目的 API 钥匙（中转站 / 官方 API 均可）；
- 同时在好几个项目里干活的人，可以给每个项目建一条档案，随点随切。

切换时会重启 Codex，重启后即按新线路工作。小条只在 Codex 窗口存在时出现，Codex 关掉或最小化时自动隐藏，不占桌面、不进托盘。

## 它是怎么工作的

Codex 的线路写在 `config.toml` 里。本工具用一个**固定的 provider id**（默认 `key_switcher`）管理配置：

- **订阅档**：`[model_providers.key_switcher]` 段写 `requires_openai_auth = true`，Codex 走你登录的账号订阅；
- **API 档**：同一段写该档案的 `base_url`，并挂一个 auth 命令 —— Codex 需要钥匙时，会调用随附的 `token-broker.ps1`，由它解密当前档案的钥匙并输出。

因为 provider id 恒定，切换时不需要迁移会话和历史记录。每次改 `config.toml` 前，本工具都会先把原文件备份到 `backups/` 目录。

另有 **whale 模式**：如果你已经在用鲸鱼（api-balance-whale）的路线切换，可以把模式设为 `whale`，本工具改为换鲸鱼的令牌文件并调用它的 `provider-route.mjs --apply-toggle` 完成切换。默认是 `standalone`，不需要鲸鱼。

## 安装

环境要求：Windows 10/11、已安装 Codex 桌面应用、Python 3.10+（只用标准库，无第三方依赖）。

1. 把本仓库下载/克隆到任意目录，例如 `C:\Tools\codex-key-switcher\`。
2. 把 `profiles.example.json` 复制一份，改名为 `profiles.json`，按下面说明改成你自己的档案。
3. 启动小条：

   ```powershell
   pythonw switcher.py
   ```

   想开机自启：建一个计划任务或把快捷方式放进启动文件夹，目标写
   `pythonw.exe <本目录>\switcher.py` 即可（无黑框、无窗口）。

4. 打开 Codex，小条会贴在窗口右边缘。点任意一条档案即切换。

## 配置档案（profiles.json）

所有档案都在 `profiles.json` 里，**想加几条加几条，名字随便改**，改完存盘小条会自动重载，不用重启小条。

```json
{
  "settings": {
    "mode": "standalone",
    "provider_id": "key_switcher",
    "codex_home": "",
    "restart_codex_on_switch": true,
    "whale": { "route_mjs": "", "node": "" }
  },
  "profiles": [
    { "id": "subscription", "name": "会员订阅", "type": "subscription", "model": "" },
    { "id": "project-a", "name": "项目A", "type": "api", "base_url": "https://your-relay.example.com", "model": "" },
    { "id": "project-b", "name": "项目B", "type": "api", "base_url": "https://your-relay.example.com", "model": "" }
  ]
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `id` | 档案的内部编号，英文/数字/连字符，同一文件里不重复；钥匙文件按它命名，改 id 等于新建档案 |
| `name` | 显示在小条上的名字，随便写、随时改 |
| `type` | `subscription`（账号订阅）或 `api`（API 钥匙） |
| `base_url` | 仅 api 档案：你的中转站或 API 地址 |
| `model` | 可选：切到这条档案时同时把 Codex 的 `model` 改成它；留空表示不改模型 |
| `settings.mode` | `standalone`（默认）或 `whale` |
| `settings.codex_home` | Codex 配置目录；留空时依次取环境变量 `CODEX_HOME`、`~/.codex` |
| `settings.provider_id` | 写进 config.toml 的 provider id，一般不用改 |
| `settings.whale.route_mjs` | 仅 whale 模式：鲸鱼 `provider-route.mjs` 的路径 |

订阅档案通常只需要一条。不喜欢示例里的「项目A / 项目B」名字？直接改 `name` 就行，`id` 保持不变则已保存的钥匙不受影响。

## 填钥匙

点小条底部的「设置钥匙」，在对应档案那一行粘贴钥匙并保存。之后点小条上那一行即可切过去。

- 钥匙粘贴后立即用 **Windows DPAPI（CurrentUser）** 加密，存为 `keys/<档案id>.dpapi`；
- 明文钥匙不写进任何文件、不进日志；换到某条 API 档案时，当前钥匙的密文会复制为 `current-token.dpapi`，由 `token-broker.ps1` 在 Codex 调用时解密输出；
- DPAPI 密文只有**本机当前 Windows 账号**能解开，拷到别的电脑/别的账号无效。

## 安全说明

- **钥匙只存本机**：本工具没有任何上传、联网发送钥匙的行为；切换只改本机 `config.toml` 并重启 Codex。
- `profiles.json`、`keys/`、`current-token.dpapi`、`backups/` 都已写进 `.gitignore`，**不要**把它们提交到任何仓库——`profiles.json` 里虽然没有钥匙明文，但包含你的中转站地址。
- 分享这个工具给别人时，只发仓库代码（`switcher.py`、`token-broker.ps1`、`profiles.example.json` 等），每个人在自己电脑上填自己的钥匙。
- 每次切换前自动备份 `config.toml` 到 `backups/`；切坏了把最新的备份拷回 Codex 配置目录覆盖 `config.toml`，再重启 Codex 即可回滚。

## 命令行（可选）

```powershell
python switcher.py --detect            # 打印当前生效的档案 id
python switcher.py --switch project-a  # 直接切换到指定档案
python switcher.py --save-key project-a  # 从标准输入读一行钥匙，加密保存
python switcher.py --clear-key project-a # 清除某档案已保存的钥匙
```

## 卸载

关掉小条（点右上角 ✕ 或结束 `pythonw.exe` 进程），删掉本目录即可。若用 standalone 模式切过线路，`config.toml` 里会留有 `key_switcher` 段：把 `backups/` 里最早的那份备份拷回覆盖，或手动删掉 `[model_providers.key_switcher]` 段并把顶层 `model_provider` 改回你原来的值。

## License

MIT
