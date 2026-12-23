# Muse 多账号中转（逆向桌面会话 → OpenAI 兼容 → Cherry Studio）

> 最后更新：2026-12-17　适用：Muse Windows 6.22.0.0（`Facebook.Muse_8xx8rvfyw5nnt`）

## 一句话

把桌面版 Muse 的登录态解出来，走 `muse.ai` 网页版内部协议（Noise XX + VM 网关），
封成 `127.0.0.1:8490` 的 OpenAI 兼容接口；多账号靠 `Authorization: Bearer acct<别名>` 路由，
在 Cherry Studio 里呈现为 `mu_<别名>` 系列 provider。

**风险**：这是逆向接口，Meta 随时可能改协议导致失效；仅供你本机自有账号使用。

## 凭据解密链（离线，不上传）

`%LOCALAPPDATA%\Packages\Facebook.Muse_8xx8rvfyw5nnt\LocalState\auth\muse.auth.tokens\`

| 文件 | 内容 |
|---|---|
| `6E6174...7631.bin` | NativeCredentials：FRL/ABRA/refreshToken 等 |
| `72656E...7631.bin` | renewed_cookie_session：`.muse.ai` cookies |

格式是 PKCS#7 EnvelopedData：

1. 内层 **DPAPI blob**（`CurrentUser`）解出 32B **KEK**；
2. RFC3394 `id-aes256-wrap` 解开 40B 包裹，得到 32B **CEK**；
3. `aes-256-gcm`（nonce 12B）解出 JSON；
4. cookie 文件里的 `receipt.data` 是 base64(JSON cookie 数组)，含 `hatch_sess` / `hatch_vml`。

`extract_cookies.py` 已实现全链，输出 Playwright `storage_state.json`，不打印任何值。

## 会话建立（bootstrap）

参考 `manishkumar1601/muse-ai-api`（MIT），本目录内有修改版：

- `GET https://muse.ai/api/session` → 当前已分配 VM 的 `vm_id` / `endpoint_url`
  （`POST /api/hatch/lease-vm` 在 VM 已占用时会 403，属预期）。
- `POST /api/hatch/vm/wake`、`/api/hatch/token`、`/api/hatch/noise-notary-token`
  **必须带 `Sec-Fetch-Site: same-origin` 等浏览器同源头**，否则 403（GitHub 修复来源：deeeeone/anvil-provider-muse）。
- 得到短时 `auth_token`/`notary_token` 后走 `wss://hatch.metaaivm.com/v1/noise`
  的 Noise XX 握手；token 过期会自动重新 bootstrap。

## 使用

```bat
:: 绑定当前客户端登录态为一个账号（别名例如 6309）
python 绑定账号.py 6309

:: 启动中转（端口 8490）
启动中转.cmd

:: 把账号写进 Cherry Studio
python 配置Cherry.py
```

> 前提：Muse 客户端已登录且会话在有效期内。cookie 过期后重新运行 `绑定账号.py`。
> 同一账号绑定第二次时会覆盖旧快照（客户端凭据轮换后的正确做法）。

- 接口：`GET /healthz`、`GET /v1/models`、`POST /v1/chat/completions`（流式/非流式）、
  `POST /v1/responses`、`POST /v1/messages`。
- 模型：`muse-spark`。
- 多账号：每个 provider 的 `apiKey` 是 `acct<别名>`；中转据此选
  `accounts/<别名>/session.json` 与 `storage_state.json`，每个账号独立 VM 客户端池。
- 不写账号时走 `session.json`（最后绑定的账号，绑定脚本会自动初始化）。
- **会话模式（2026-12-18 定稿）**：所有请求共用一个固定 Muse 会话（同一个窗口），
  跨请求、跨重启续接上下文。实现见 `src/server/handler.ts` 的
  `sessions.get("shared-muse-session")`。不要再改回"每次新会话"。
- **不依赖客户端常驻**：每次新建连接都用 cookie 重新 bootstrap 租 VM；
  VM 会话失效（ack 超时 / 401/403 / 连接关闭）会自动丢弃连接池并重试一次。
  已实测：Muse 客户端完全关闭时，接口仍返回 200 且上下文续接正常。

## 客户端切换账号（2026-12-21 新增）

Muse 是 Store(MSIX) 打包应用，**不能多开**：单实例、数据目录固定。
所以照千问 qwenwork_switch 的思路做「账号快照 + 切号」：

    python muse_switch.py --status        看当前登录 / 客户端在不在跑
    python muse_switch.py --bind 别名     把当前登录态绑定为快照
    python muse_switch.py 别名            切换（存快照→退出→写凭据→重启→校验）
    python muse_switch.py --dry-run 别名  只演示
    python muse_switch.py --restore       回滚最近一次自动备份
    python muse_switch.py --clear-local   本地清凭据（不吊销快照）并重启到登录页
                                          —— 先 --bind 存好当前号，再清、登第二个号、再 bind

- 快照目录：`client_accounts/<别名>/`（与中转的 `accounts/` **分开**，不干扰中转）
- 快照内容：`auth/muse.auth.tokens/`（NativeCredentials + cookie session）、
  `auth/defaults.json`、WebView2 profile 的 `Network/Cookies`、
  `Local Storage`、`Session Storage`、`Preferences`
- 账号标识：解密 NativeCredentials 的 `abraUserID`（只读，不打印令牌值）
- **WebView2 的 `Network/Cookies` 被客户端独占锁**（连共享读都打不开），
  所以绑定/切换前必须先杀掉 Muse.Root.exe；抄完再重新拉起
- 切换命令：`explorer.exe shell:AppsFolder\Facebook.Muse_8xx8rvfyw5nnt!App`
- 校验：写回后等客户端起来，回读 user_id；不一致自动回滚到切换前备份
- 不要点客户端里的「退出登录」，那会吊销旧快照（同 TRAE CN 的教训）
- 界面：签到中心合集新增「Muse」标签（`panels/muse.py` + apps/muse/muse_widget.py），
  布局照千问挂件：标题 + 刷新 → 副标题 → 卡片列表（**名字=备注**，没有备注才显示别名；
  **双击名字直接改备注名**）→ 底部「更新于 HH:MM:SS」+ 右下角 **≫**。
  千问的菜单里有什么这边就有什么：**自动识别并保存（刷新当前账号）/ 删除账号 /
  登录新账号（清凭证+换设备码）**。顶部不再放大按钮；「当前」绿标签固定宽居中不裁字，
  当前卡片不再重复一个「当前」按钮；**卡片名字 9pt、详情 8pt**（挂件窄，横向拉小不裁字）

**尺寸记忆（2026-12-21 修）**：`hub/window.py` 的 `_sync` 每 900ms 跑一次，原来只要
「底部空白 > 40px」就 `_fit_window()` 缩窗口 —— 往下拉大看第二个账号，900ms 后又弹回原样。
现在：**用户手动拖过的标签页（在 `_frozen` 里）只许变大、不许缩回**。
另外两个账号 `default_1569`（gmail）和 `muse0381`（qq）各自一套设备码，实测一致
- 账号备注：`meta.json` 里的 `note` 字段；界面上**双击卡片账号名或备注行**即可改，
  也有「备注…」按钮和 `--note 别名 文本`。Muse 本地**不保存 email**（凭据、首页 HTML、
  日志、WebView2 里都没有），所以邮箱只能手填
- 菜单（≫，与千问同款）：**刷新当前账号（自动识别）**（`--sync`，见过就刷新、没见过
  按 user_id 后 4 位自动新增，名字自动起，不用手动绑定）、**删除账号**（`--remove`）、
  **清除本地凭证（换设备码）**（`--clear-local`）。主按钮就是「自动识别并保存」

### 设备码（2026-12-21 查证）

Muse 认的「设备码」是 **它自己生成的 5 处本地值**，不是硬件机器码：

| 位置 | 值 |
|---|---|
| `auth/device-id` | AuthDurableDeviceID（UUID，大写） |
| `AuthRollout/device-v1.json` | `deviceID`，与上面同一个值 |
| `install-id.txt` | 安装 ID（UUID） |
| `node-id.txt` | 本机 node id（电脑控制用） |
| WebView2 `Preferences` | `edge.services.signin_scoped_device_id` |
| WebView2 `Local State` | `user_experience_metrics.client_id2`（指标 client id，保留路径前缀只换 UUID） |

**不换的**：`edge_profile_id` / `enterprise_profile_guid`（WebView2 自己的 profile 标识，
换了对登录没好处）、`MachineGuid`（系统值，不动）。

- 全盘扫过 Muse LocalState，上面就是全部出现位置；`MachineGuid` 只在 node id
  读不到种子时当兜底（「No machine seed for the node id」），跟登录无关。
**一号一码（2026-12-21 定稿）**：设备码文件（device-id / AuthRollout / install-id /
node-id / Preferences / Local State）都在 `SNAP_*_FILES` 里，**跟着账号快照走**：
绑定/刷新快照时把当前设备码存进去，切换账号时把它还原成目标账号那一套。
旧快照没设备码的，`switch_to` 会先调 `ensure_account_device` 给它生成一套写进快照。
**客户端重启、刷新快照、同账号再点切换，都不会换码**；只有 `--clear-local` /
「登录新账号」才换新码（`--keep-device` 可保留）。

- `--clear-local` 默认会把设备码换成新的（`--keep-device` 则不换）；
  `--random-device` 只换设备码（调试用，手动换码）；`--device` 看当前值。
- 实测：换完设备码重启，登录态仍在原账号（客户端不拿它校验登录）；
  清凭据后换新设备码会停在登录页，可直接登第二个号。

## 文件

| 文件 | 作用 |
|---|---|
| `muse_switch.py` | 账号快照 / 切号 / 校验 / 回滚（CLI） |
| `muse_widget.py` | 切换账号挂件界面（PyQt5） |
| `extract_cookies.py` | 从 Muse DPAPI 存储离线提取 cookie |
| `绑定账号.py` | 提取 + bootstrap 验证 + 落盘账号快照 |
| `配置Cherry.py` | 写 `mu_*` provider 到 Cherry Studio |
| `src/bootstrap/session.ts` | 会话建立（已打同源头 + `/api/session` 补丁） |
| `src/server/handler.ts` | 每账号独立 HatchClient 池 |
| `.env` | 端口/路径/TZ |

## 验证记录（2026-12-17）

- `python 配置Cherry.py --dry` → 正确生成 `mu_default` provider 计划。
- `npx tsc --noEmit` → 0 错误。
- 冒烟：`/healthz` 200；`/v1/models` 返回 `muse-spark`；
  `POST /v1/chat/completions` 带 `Bearer acctdefault` 返回模型回复（含文本）。

## 回滚

- 卸载 Cherry provider：`python 配置Cherry.py --remove`。
- `hub/cherry_sync.py` 的改动仅限新增 `mu` 前缀/标签，备份在
  `hub/cherry_sync.py.bak-before-muse-20261217`。
