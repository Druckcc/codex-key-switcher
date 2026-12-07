# Codex Key Switcher（Codex 多钥匙切换 · 鲸鱼面板补丁）

给鲸鱼（api-balance-whale）面板加的一块「项目钥匙切换」区，让你在 **账号订阅** 和 **多个项目的 API 钥匙** 之间随点随切：

- 平时用自己的会员订阅；
- 做哪个项目，就在鲸鱼面板里点哪个项目的钥匙；
- 每条项目档案单独填/换/清钥匙，钥匙只加密存在本机。

> **形态说明**：本仓库的上一版是一个贴在 Codex 窗口边的独立悬浮小条。实践下来，切换这种事就应该长在你已经在用的工具里，而不是再往桌面上挂一个外挂——所以新版改为直接给鲸鱼面板打补丁，旧的小条代码已从仓库移除。

## 前提

- Windows 10/11，已安装 Codex 桌面应用；
- 已经在用鲸鱼（api-balance-whale），且鲸鱼的路线已配好：中转站地址、模型、生效令牌都在 `provider-route.json` 里就位，原生的「订阅 / 中转站 API」二选一能正常切换；
- 打补丁需要 `git` 在 PATH 里（只用来 `git apply` 两个 diff 文件）。

## 它是怎么工作的

鲸鱼原生只有两个档位：订阅 / 中转站 API，且中转档只有一份生效令牌。本补丁在它上面加了一层**多档案**：

- 每条中转档案 = 一个名字 + 一把钥匙，钥匙用 **Windows DPAPI（CurrentUser）** 加密后单独存一个文件；
- 切到某条档案 = 先把这条档案的令牌文件换成当前生效的那份（换之前整份备份），再**复用鲸鱼原生的 apply-toggle 链**落档（备份 config 与会话、迁移会话的 provider、重写 config、重启 Codex），和你手点原生二选一走的是同一条路；
- 中转档之间互切（已经在中转档）只换令牌 + 在 route 锁保护下重启 Codex 让它重读，不再全量走一遍迁移；
- 切回「会员订阅」就是原生订阅档。

档案数据放在鲸鱼的**数据目录**里（`<Codex 数据目录>\whale-widget\provider-profiles\`，含 `profiles.json`、每把钥匙一个 `.dpapi`、换令牌前的 `backups\`），不在插件安装目录里，鲸鱼更新覆盖不到。

## 补丁内容

| 文件 | 类型 | 说明 |
| --- | --- | --- |
| `runtime/provider-profiles.mjs` | 新增（整文件） | 多档案存储、DPAPI 钥匙管理、切换调度 |
| `scripts/profile-token-set.ps1` | 新增（整文件） | 从 stdin 读钥匙 → DPAPI 加密落盘，明文不落盘、不进日志、不回显 |
| `runtime/dispatcher.mjs` | 修改（diff） | 新增 4 条 `/api/provider-profiles*` 路由 |
| `desktop/ui/account-view.js` | 修改（diff） | 原「Codex 消耗线路」下方加「项目钥匙切换」区与「设置钥匙」面板 |

两个修改文件的逐处改动说明见 [`patch/CHANGES.md`](patch/CHANGES.md)（diff 打不上时按它手工搬）。

## 安装

```powershell
cd patch
.\reapply.ps1 -PluginDir <你的鲸鱼插件目录>
```

不传 `-PluginDir` 时默认找 `%USERPROFILE%\plugins\api-balance-whale`。脚本会先把插件里将被动到的文件备份到 `patch\last-reapply-backup\<时间>\`，再装新文件、打 diff（已打过的会自动跳过）。装完**重启鲸鱼挂件**，打开鲸鱼菜单，「Codex 消耗线路」下面就多出「项目钥匙切换」。

## 档案

首次打开面板时自动生成四条预置档案：**会员订阅**（无需钥匙）和 **项目A / 项目B / 项目C**（各需填一把钥匙）。

想改名、加档案、删档案：直接改数据目录里的 `profiles.json`，面板下次打开即按新表渲染。每条档案字段：

| 字段 | 说明 |
| --- | --- |
| `id` | 内部编号，只许小写字母/数字/连字符（`^[a-z0-9-]{1,40}$`）；钥匙文件名按它定，改 id 等于新建档案 |
| `name` | 显示名，随便写 |
| `kind` | `subscription`（订阅，只留一条）或 `relay`（中转钥匙档案） |
| `tokenFile` | 仅 relay：该档案的 DPAPI 文件名，如 `project-a.dpapi` |

填钥匙在面板里完成：点「设置钥匙」，在对应档案那行粘贴并保存。之后点档案行即切换（会弹确认框，因为 Codex 要关重开）。

## 安全说明

- 钥匙明文只经面板密码框 → 鲸鱼进程内请求 → 分发器 → `profile-token-set.ps1` 的 stdin 这一条路，加密后才落盘；不回显、不写日志、不进命令行参数；
- DPAPI 密文只有**本机当前 Windows 账号**能解开，拷到别的电脑/账号无效；
- 钥匙类接口出错只回通用文案，不透传底层异常；
- 本补丁没有任何联网发送钥匙的行为，切换只动本机文件与本机进程。

## 鲸鱼更新后

鲸鱼更新可能把插件文件盖回原版（档案数据在数据目录里，不受影响）。重新跑一遍 `patch\reapply.ps1` 即可：它先备份当前版本再重打。若新版鲸鱼改动较大、diff 打不上，脚本会停下报错——这时按 [`patch/CHANGES.md`](patch/CHANGES.md) 里定位锚点（搜 `provider-profiles` / `whale-profile`）把改动段手工搬过去，不要整文件硬覆盖。

## 回滚

不要这个功能了：把 `patch\last-reapply-backup\<最近一次>\` 里备份的 `runtime\dispatcher.mjs`、`desktop\ui\account-view.js` 拷回插件同名位置，删掉插件里新增的 `runtime\provider-profiles.mjs`、`scripts\profile-token-set.ps1`，重启挂件即可。数据目录里的 `provider-profiles\` 留着不碍事，想清干净再删。

## License

MIT
