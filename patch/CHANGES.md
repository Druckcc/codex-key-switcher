# 补丁对鲸鱼原有文件的改动说明

补丁只**新增**两个文件（`runtime/provider-profiles.mjs`、`scripts/profile-token-set.ps1`，整文件收录在 `files/` 下），对鲸鱼原有的两个文件只做增量修改。修改以 unified diff 形式收录（`files/runtime/dispatcher.mjs.diff`、`files/desktop/ui/account-view.js.diff`），本文件用文字把每处改动讲清，方便鲸鱼大版本变化、diff 打不上时手工搬运。定位锚点：在改后文件里搜 `provider-profiles`（dispatcher 与新模块）和 `whale-profile`（account-view 的样式与行元素）。

## runtime/dispatcher.mjs（共 2 处）

1. **加一行 import**：在原有
   `import { providerRouteStatus, scheduleProviderToggle } from './provider-route.mjs';`
   之后加
   `import { profilesStatus, scheduleProfileSwitch, setProfileKey, clearProfileKey } from './provider-profiles.mjs';`
2. **加一段路由**：在 `POST /api/provider-route` 的处理块之后、`/api/insights` 之前，插入 4 条路由：
   - `GET /api/provider-profiles` → `profilesStatus()`（档案列表、当前档、是否已填钥匙）；
   - `POST /api/provider-profiles/switch` → `scheduleProfileSwitch(body.id)`；
   - `POST /api/provider-profiles/key` → `setProfileKey(body.id, body.key)`；
   - `POST /api/provider-profiles/key/clear` → `clearProfileKey(body.id)`。
   
   钥匙类接口的错误处理刻意只回通用文案（「钥匙保存失败，请重试」之类），**不透传底层异常、不回显任何输入内容**。方法不符一律 405，与该文件既有风格一致。

## desktop/ui/account-view.js（共 4 处）

1. **加一行状态变量**：在 `routeButton / routeStatus` 声明之后加
   `let profilesBox = null, profilesStatusEl = null, keyPanel = null, profilesData = null, profilesBusy = false;`
2. **加一组档案函数**（约 79 行）：在原生 `toggleRoute()` 函数之后、`refresh()` 之前插入 `loadProfiles / renderProfiles / switchProfile / renderKeyPanel` 四个函数。要点：
   - 档案行渲染成按钮：名称＋状态（`✓ 当前` / `订阅` / `已填钥匙` / `先填钥匙`），当前档 `aria-pressed=true`；
   - 点行切换前用与原生一致的确认框（提醒 Codex 会自动关重开、未完成生成会中断）；
   - 没填钥匙的档案被点到时不报错，而是展开下方「设置钥匙」面板引导先填；
   - 设置钥匙面板逐条档案一行：密码框＋「保存」＋「清除」，保存走 `POST /api/provider-profiles/key`，成功后清空输入框并刷新列表。
3. **样式字符串末尾追加**：在 `init()` 里那段 `.whale-account-card{...}` 的 CSS 文本末尾，续上 `.whale-profiles`、`.whale-profile-row`、`.whale-profile-state`、`.whale-key-toggle`、`.whale-key-panel`、`.whale-key-row`、`.whale-key-name`、`.whale-key-input` 八条规则（配色沿用面板既有的 `#9fcbd5 / #237f91 / #173d48`）。
4. **init 里挂载 UI**：在原生线路按钮与 `loadRoute()` 之后插入——标题「项目钥匙切换」→ 档案容器 `div.whale-profiles` →「设置钥匙」开关按钮 → 钥匙面板 `div.whale-key-panel`（初始 hidden）→ 一行说明文字 → 调 `loadProfiles()` 拉数据渲染。

## 新增文件要点（便于对照搬运）

- `runtime/provider-profiles.mjs`：多档案层本体。档案状态存数据目录 `whale-widget/provider-profiles/profiles.json`，每条中转档案一把钥匙、一个 DPAPI 文件。切换时先把目标档案的令牌文件换成生效令牌（换前整份备份到 `backups/<时间戳>/`），再复用原生 `scheduleProviderToggle()` 落档；中转档之间互切只换令牌＋在 route 锁内重启 Codex。预置档案在文件顶部 `DEFAULT_PROFILES`，示例为会员订阅＋项目A/B/C。
- `scripts/profile-token-set.ps1`：从 stdin 读一把钥匙，DPAPI（CurrentUser）加密后 base64 写到指定目标文件；格式与鲸鱼原有 `provider-token.ps1` 的解密完全同构。明文不回显、不落盘、不进日志。
