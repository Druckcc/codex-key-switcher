# 补丁对鲸鱼原有文件的改动说明

补丁只**新增**两个文件（`runtime/provider-profiles.mjs`、`scripts/profile-token-set.ps1`，整文件收录在 `files/` 下），对鲸鱼原有的四个文件只做增量修改。修改以 unified diff 形式收录（`files/runtime/dispatcher.mjs.diff`、`files/desktop/ui/account-view.js.diff`、`files/desktop/ui/widget.html.diff`、`files/desktop/ui/dashboard.js.diff`），本文件用文字把每处改动讲清，方便鲸鱼大版本变化、diff 打不上时手工搬运。定位锚点：在改后文件里搜 `provider-profiles`（dispatcher 与新模块）和 `whale-profile` / `whale-add`（account-view 的样式与行元素）。

> 第四轮起新增 `dashboard.js` 的改动（见下节）；同轮 README 新增「前置：先装鲸鱼插件」一节（仓库说明变更，不动插件文件）。

## runtime/dispatcher.mjs（共 2 处）

1. **加一行 import**：在原有
   `import { providerRouteStatus, scheduleProviderToggle } from './provider-route.mjs';`
   之后加
   `import { profilesStatus, scheduleProfileSwitch, setProfileKey, clearProfileKey, createProfile, deleteProfile } from './provider-profiles.mjs';`
2. **加一段路由**：在 `POST /api/provider-route` 的处理块之后、`/api/insights` 之前，插入 6 条路由：
   - `GET /api/provider-profiles` → `profilesStatus()`（档案列表、当前档、是否已填钥匙、可清/可删标记）；
   - `POST /api/provider-profiles/switch` → `scheduleProfileSwitch(body.id)`；
   - `POST /api/provider-profiles/key` → `setProfileKey(body.id, body.key)`；
   - `POST /api/provider-profiles/key/clear` → `clearProfileKey(body.id)`；
   - `POST /api/provider-profiles/create` → `createProfile(body.name, body.key)`（面板自助添加档案）；
   - `POST /api/provider-profiles/delete` → `deleteProfile(body.id)`（只许删自建档案）。

   钥匙类接口的错误处理刻意收紧：保存/清除失败只回通用文案（「钥匙保存失败，请重试」之类），**不透传底层异常、不回显任何输入内容**。方法不符一律 405，与该文件既有风格一致。

## desktop/ui/account-view.js（共 3 处）

1. **加两行状态变量**：在 `routeButton / routeStatus` 声明之后加档案区与添加面板的状态变量（`profilesBox / profilesStatusEl / keyPanel / profilesData / profilesBusy`、`addPanel / addNameInput / addKeyInput`）。
2. **加一组档案函数**（约 94 行）：在原生 `toggleRoute()` 函数之后、`refresh()` 之前插入 `loadProfiles / renderProfiles / switchProfile / renderKeyPanel` 四个函数。要点：
   - 档案行渲染成按钮：名称＋状态（`✓ 当前` / `订阅` / `已填钥匙` / `先填钥匙`），当前档 `aria-pressed=true`；
   - 点行切换前用与原生一致的确认框（提醒 Codex 会自动关重开、未完成生成会中断）；
   - 没填钥匙的档案被点到时不报错，而是展开下方「设置钥匙」面板引导先填；
   - 设置钥匙面板逐条中转档案一行：密码框＋「保存」＋「清除」（原钥匙档不渲染「清除」）＋自建档案多一个「删除」（二次确认）；保存走 `POST /api/provider-profiles/key`，成功后清空输入框并刷新列表。
3. **样式与 init 挂载**：`init()` 里那段 `.whale-account-card{...}` 的 CSS 文本整体加长（原有规则不动，续上档案区规则），并改了菜单的组装顺序：
   - 样式新增 `.whale-profiles`、`.whale-profile-row`、`.whale-profile-state`、`.whale-key-toggle`、`.whale-key-panel`、`.whale-key-row`、`.whale-key-name`、`.whale-key-input`、`.whale-add-toggle`、`.whale-add-panel`、`.whale-add-input`、`.whale-add-row` 十余条（配色沿用面板既有的 `#9fcbd5 / #237f91 / #173d48`）；
   - **滚动修复**：档案列表 `.whale-profiles` 与设置钥匙面板 `.whale-key-panel` 各自限高＋`overflow-y:auto`（36vh / 42vh），菜单本体 `.whale-account-menu` 也可纵向滚动——展开设置钥匙后下方内容顶得下去、滚得到，不再被覆盖；
   - **菜单顶部不再渲染「API 余额 / Codex 订阅」页签**：删掉原有的模式按钮组、模式说明段与模式跳转按钮，展示模式固定为现值；`setMode` 与 `/api/display-mode` 的同步逻辑和后端路由保留不动，`status` 行保留作线路报错提示；
   - 在原生线路按钮与 `loadRoute()` 之后插入——标题「项目钥匙切换」→ 档案容器 `div.whale-profiles` →「设置钥匙」开关按钮 → 钥匙面板 `div.whale-key-panel`（初始 hidden）→「＋ 添加钥匙」开关按钮 → 添加面板 `div.whale-add-panel`（名字输入框＋钥匙密码框＋保存/取消，保存走 `POST /api/provider-profiles/create`）→ 一行说明文字 → 调 `loadProfiles()` 拉数据渲染。

## desktop/ui/widget.html（共 1 处）

设置对话框里「记录本机 token 用量与任务状态」那条帮助文字删掉后半句（原文提示去菜单顶部切换到「Codex 订阅」页签——页签已不存在，留着会误导），只保留「不发送聊天内容。」。其余内容一字未动。

## desktop/ui/dashboard.js（共 3 处，第四轮新增）

鲸鱼菜单的页面组织在这个文件里：它原本现造一条底部页签栏（`nav.whale-dashboard-tabs`，概览/用量/设置三按钮），把菜单内容重组成三页。本轮只删前端呈现，后端路由与数据未动：

1. **初始页改设置页**：`page` 初值 `overview` → `settings`，文件末尾的收尾调用 `select('overview')` → `select('settings')`。
2. **删页签栏生成**：删掉 `nav` 页签栏的创建与插入、三按钮的生成循环与页签方向键（左右/Home/End）监听；三个面板只保留 `id` 与 `role=tabpanel` 标注，不再生成对应按钮。
3. **`select()` 恒定落在设置页**：忽略传入页名，`page` 恒为 `settings`，概览/用量两页恒 `hidden`，并停掉用量页 legacy 轮询的启动——外部残留调用（如宠物气泡的 `WhaleDashboard.select('usage')`）也只会回到设置页。设置页就是「Codex 消耗线路」与「项目钥匙切换」所在页，打开菜单直接到位。

## 新增文件要点（便于对照搬运）

- `runtime/provider-profiles.mjs`：多档案层本体。档案状态存数据目录 `whale-widget/provider-profiles/profiles.json`，每条中转档案一把钥匙、一个 DPAPI 文件。切换时先把目标档案的令牌文件换成生效令牌（换前整份备份到 `backups/<时间戳>/`，带 meta），再复用原生 `scheduleProviderToggle()` 落档；中转档之间互切只换令牌＋在 route 锁内重启 Codex。要点：
  - **原钥匙保全**：鲸鱼自带的那把钥匙单独保全为 `original-token.dpapi`——首次换令牌前从当时的生效令牌捕获（错过首次则从「上一档为订阅档」的最早备份自举）。切回订阅档时先把被替换的令牌按原备份链备份，再把原令牌恢复到生效位置，全过程只记哈希日志。这样原生二选一切回中转档时读到的永远是鲸鱼原钥匙，不会被最后一把项目钥匙顶替。
  - **原钥匙档案行**：原钥匙本身也是一条预置档案（示例名 `relay-main`，`builtin: 'original'`），令牌源就是保全文件本体、不复制第二份；可重填（重填会同步刷新保全与仍在用旧原钥匙的生效文件），不可清除、不可删除。旧版 `profiles.json` 没有这条时，模块会在订阅档之后自动补插（迁移逻辑在 `ensureStore`）。
  - **自助添加/删除**：`createProfile(name, key)` 新建 `custom-<时间戳>` 档案（同名拒绝、名字 1–40 字），`deleteProfile(id)` 只许删 `custom` 档案且当前档不可删；预置档案最多清钥匙。
  - 预置档案在文件顶部 `DEFAULT_PROFILES`：会员订阅＋原钥匙（relay-main）＋项目A/B/C。
- `scripts/profile-token-set.ps1`：从 stdin 读一把钥匙，DPAPI（CurrentUser）加密后 base64 写到指定目标文件；格式与鲸鱼原有 `provider-token.ps1` 的解密完全同构。明文不回显、不落盘、不进日志。
