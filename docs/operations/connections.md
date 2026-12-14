# 连接

三种接法可以混用。同一账号只接入一次，避免重复处理事件。

| 接法 | 配置位置 | 连接目标 | 平台名 | 凭据 |
|---|---|---|---|---|
| 原生 Satori | `basic.network` | LLBot 原生 Satori、Ir 面板等 | 对端上报，LLBot 为 `llonebot` | `SATORI_TOKEN_n` |
| OneBot 11 边界 | `plugins.server.adapters` | LLBot 的 OneBot 11 正向 WebSocket 服务 | `qq-client` | `ONEBOT_TOKEN_n` |
| QQ 官方机器人 | `plugins.server.adapters` | QQ 开放平台 WebSocket 网关 | `qq` | `QQBOT_APP_ID_n`、`QQBOT_SECRET_n` |

切换接法若会改变平台名，先核对按平台保存的群功能开关、指令统计和订阅。LLBot 切换接入方式时参考[切换到 v2](cutover.md) 第 8 步。QQ 官方应用的个人绑定可通过下文的账号关联流程合并。

## 原生 Satori：`basic.network`

每条是一个 WebSocket 连接，一个连接可以带多个账号（对端在同一端点暴露几个登录，就只需一条）。

```yaml
basic:
  network:
    - type: ws
      host: "127.0.0.1"
      port: 5500
      path: ""
      token: "${{ env.SATORI_TOKEN_1 :- }}"
    - type: ws                 # 远程主机走 wss
      host: "bot.example.com"
      port: 443
      path: "/satori"
      secure: true
      token: "${{ env.SATORI_TOKEN_2 :- }}"
```

- `secure: true` 时用 `wss://` / `https://`，默认 `false`（satori-python `WebsocketsInfo`）。Ir 面板必须开（现场记录）。
- 同一台机器上的多个 LLBot 实例各用自己的 Satori 端口。
- 只用进程内适配器时把 `network` 改成 `[]`。

## OneBot 11 边界：`plugins.server`

```yaml
plugins:
  server:
    adapters:
      - endpoint: "ws://127.0.0.1:3001"
        access_token: "${{ env.ONEBOT_TOKEN_1 :- }}"
      - endpoint: "ws://127.0.0.1:3002"
        access_token: "${{ env.ONEBOT_TOKEN_2 :- }}"
```

- 每个 LLBot 实例一条。`$path` 可省略，默认 `otae_bot.boundary.onebot11:OneBotBoundaryAdapter`。
- 由 bot 进程内的 entari-plugin-server 以 direct-adapter 模式加载（`otae_bot/application.py`、`otae_bot/boundary/__init__.py`）。bot 主动连 `endpoint`，即 LLBot 一侧是服务端。
- 声明了 `plugins.server` 但插件加载失败时，bot 直接报错退出（`RuntimeError`），不会无声地少一个账号。

LLBot 每个实例要开的（LLBot 侧的配置项名称来自现场，代码里核对不到）：

- OneBot 11 的正向 WebSocket 服务（LLBot 的 `ob11` 连接里 `type: ws` 的一项），启用；
- 监听 `127.0.0.1`，每个实例一个不同端口，与 `endpoint` 一致；
- 设令牌，写进 `.env` 的 `ONEBOT_TOKEN_n`。

### 进程内服务的监听地址

entari-plugin-server 一定会起一个 uvicorn 服务，bot 自己不连它。边界层强制：

- `host: 127.0.0.1`，令牌每次启动随机生成，access log 关闭；
- Linux 上改为 unix socket `.runtime/satori-server/satori.sock`（目录权限 0700），不占 TCP 端口；
- Windows 上监听 TCP `127.0.0.1:5140`（entari-plugin-server 的默认端口；现场实测同此）。端口被占用时可在 `plugins.server` 下写 `port:` 改（未实测）。该服务的 HTTP 接口不校验令牌，只靠回环地址隔离。

### 相关设置

- `otae.media.shared_filesystem`：LLBot 与 bot 在同一台机器、同一用户运行时设 `true`，图片以 `file://` 路径交给 LLBot，省去 base64。默认 `false`。
  **LLBot 以无头协议运行（`llbot.js --protocol=linux`）时不要开**：2026-11-14 线上实测，LLBot 8.3.2 收到 `file://` 图片后不再回应任何请求（图发不出、账号注册不上），只能重启该 LLBot 实例恢复。
- `otae.media.webp_above_kb`：超过该大小的 PNG 发送前转无损 WebP，默认 `0`（关闭）。2026-11-16 在测试群实测：经 LLBot 无头协议（`--protocol=linux`）发出的 WebP 图，LLBot 返回成功，但 QQ 里只显示一条空消息（同批的 PNG 正常），所以接 LLBot 无头协议时不要开。

### LLBot 无头模式的发送确认

LLBot 8.3.2 无头协议发群消息时，先发送（PbSendMsg），成功后再等 QQ 把这条消息推回给自己（最多 10 秒）以取得准确的消息序号。推回常常收不到，LLBot 便在消息**已经送达**后报 `retcode 1200 waitForSelfEcho timeout`（2026-11-14：bot-1 无头约 28% 的发送如此，有头时为 0）。

- bot 一侧：OneBot 边界把发送类动作的这种失败、以及 60 秒无回应，按「已发送、消息 ID 为空」处理，不再报错，调用方因此不会重发（`otae_bot/boundary/onebot11.py` 的 `call_api`）。
- LLBot 一侧：`scripts/ops/patch_llbot_echo.py` 让回显超时直接用 LLBot 自带的兜底结果，并把等待缩短到 3 秒。先停该 LLBot 实例再打补丁，再启动；LLBot 每次升级会覆盖 `llbot.js`，要重新打。原文件留在同目录 `llbot.js.bak-echo`。

## QQ 官方机器人（WebSocket）

1. 在 QQ 开放平台准备机器人的 AppID 和 AppSecret，确认测试群和测试用户已获准使用该机器人。
2. 在运行目录的 `.env` 里填写 `QQBOT_APP_ID_1` 和 `QQBOT_SECRET_1`。也可以由进程环境注入同名变量。多个机器人按 `_2`、`_3` 编号，每个应用各用一对变量和一条适配器配置。
3. 将下列字段合入 `entari.yml` 对应段落。只接官方机器人时用 `network: []`。混用时保留原有连接，把官方机器人追加到 `plugins.server.adapters`。

```yaml
basic:
  network: []
  prefix: ["/"]
  ignore_self_message: true
  superusers:
    qq: []

otae:
  accounts:
    - id: "qq:<机器人用户ID>"
      name: "QQ 官方机器人"
      user_id_scope: account
      proactive: false
      links: allow
      link_allowlist: []
      files: true
      quote_reply: quote

plugins:
  server:
    adapters:
      - "$path": otae_bot.boundary.qqbot:QQBotBoundaryAdapter
        app_id: "${{ env.QQBOT_APP_ID_1 :- }}"
        secret: "${{ env.QQBOT_SECRET_1 :- }}"
        allow_markdown: false
        enable_guild_login: false
        max_replies_per_message: 5
        reply_window_seconds: 3600
```

4. 用机器人登录事件中的 `self_id` 替换 `<机器人用户ID>`。AppID 用于连接鉴权，`otae.accounts[].id` 用于匹配登录账号。首次接入时可在[隔离实测](live_testing.md)中读取 `READY` 的 `user.id`，填好配置后重启。每个官方机器人都要单独配置 `proactive: false`，未匹配的账号默认允许主动投递。
5. 启动 bot，确认每个应用各有一个 `qq` 账号在线。看到一次 `does not support guild.list` 后可继续验收。按[出图服务启动说明](render_server.md)启动 render-server，检查 `GET /health` 的 `ok` 和 `warm`。

### 群聊、私聊与回复额度

- 群里可以发 `@机器人 帮助`、`@机器人 /帮助` 或 `@机器人 ef 签到`。普通群消息按 `basic.prefix` 匹配，前提是 QQ 把该事件交给机器人。引用候选菜单时直接回复序号即可。单纯引用不免指令前缀。
- 使用被动回复。每条入站消息的窗口为 60 分钟，适配器提前 30 秒停用凭证。群聊默认 5 次，私聊最多 4 次。`max_replies_per_message` 可调低两者的上限。额度用完后会尝试同会话的其他有效凭证。日志出现 `QQ passive reply blocked` 时，请用户重新发起指令。
- 保持 `allow_markdown: false`，使用普通文本和图片。多页图按实际发出的消息计次。实测已验证群聊和私聊发送 JSON、私聊接收 JSON。文件二进制直传上限为 5,000,000 字节，超过后走分片上传，分片路径已做离线验证。
- 在 QQ 群中，绑定当前账号的自动推送受 `proactive: false` 限制。共享群订阅需要同群另有可投递的在线账号。保留订阅查询和取消入口。

### 关联个人账号

1. 在一端私聊发送 `/账号关联`，5 分钟内到另一端私聊发送 `/账号关联 <口令>`。核对双方的脱敏摘要及合并方向，回复「确认」或「取消」。连续输错 5 次后等待 5 分钟再试。
2. 发送 `/账号关联 状态` 查看主账号和关联编号。副账号发送 `/账号关联 解除` 可自行解除，主账号发送 `/账号关联 解除 <序号>` 可解除指定账号。已合并的数据保留在主端，解除关联不会拆分数据。
3. 关联范围包括终末地、明日方舟和 Steam 个人绑定。Steam 个人查询优先使用当前群绑定，跨群复用不把该用户加入本群播报名单。超管、群管理、peek 和 MCSM 权限按原始账号配置。

### 终末地群统计

群内持有率、影拓和回响使用率优先按完整成员列表统计。账号缺少成员列表能力时，统计范围缩小到机器人在本群见过且已绑定的成员，图片末尾会附带说明。群刷新也只更新这部分成员。来自不同账号的已关联身份按主账号去重。若机器人只收到提及和引用事件，未互动成员可能缺席。临时获取失败时，稍后重试。

需要全局样本时，发送 `/ef 持有率 全局`、`/ef 影拓 使用率 全局` 或 `/ef 回响 使用率 全局`。指定 `@群友` 的使用率查询直接读取目标成员的绑定。

## 账号与发送

- 每个在线账号按（平台，账号 ID）登记（`otae_bot/accounts/runtime.py`），上线后取一次 `guild.list` 记下它在哪些群，15 分钟内复用，发送失败后再刷新；不支持 `guild.list` 的账号（返回未找到/未实现）记一次信息后不再重复查询。
- 指令回复走收到消息的那个账号。
- 主动消息（推送、定时）走 `otae_bot.delivery.deliver`：群消息选一个 `guild.list` 里有该群的在线账号（订阅记录的账号在群里时优先）；报「不在群」类错误时把该群从这个账号的列表里去掉并刷新。私聊优先记录的账号，其次同平台最近上线的账号，平台未知时依次尝试所有在线账号。在 `otae.accounts` 里将 `proactive` 设为 `false` 的账号（如 QQ 官方机器人）不参与主动推送：有别的选择就换账号，只有它时按「已抑制」返回，不报错、不重试。
