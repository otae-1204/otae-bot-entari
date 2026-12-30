# 终末地账号绑定流程

`/ef 绑定`（及别名 `/ef 添加账号`）只支持私聊，用户按提示依次选择服务器、绑定方式，
提交 Token 或手机号与短信验证码，最后选择要绑定的角色。

## 国际服绑定

国际服共用 SKPORT 登录。日本玩家在游戏中选择 Asia 时，机器人显示“亚服”。选择 Americas / Europe 时，机器人显示“欧美服”。[两区的游戏进度相互独立](https://endfield.gryphline.com/zh-tw/news/3837)，请按游戏内的选服结果核对角色。

1. 私聊发送 `/ef 绑定`，回复 `2`。用游戏账号登录 [SKPORT 战绩页](https://game.skport.com/endfield/game-data)，确认能看到想绑定的角色。
2. 在同一浏览器打开 [Token 页面](https://web-api.skport.com/cookie_store/account_token)。如果显示 `Unauthorized`，请重新登录。
3. 在绑定私聊中回复 `data.content` 的值或页面返回的完整 JSON。机器人会加密保存 Token，请勿在群聊中发送。
4. 同一通行证下有多个角色时，按列表序号选一个或多个，或回复“全部”。两个区角色的 UID 相同时，请用序号。
5. 发送 `/ef 账号` 核对区服和昵称。已绑定亚服、希望增加欧美服的用户可重新绑定并选择要添加的角色，无需先解绑。若提示缺少通行证账号信息，请稍后重新绑定，再查询抽卡和流水。

## SKPORT 代理设置

管理员在 `entari.yml` 的 `plugins.endfield` 配置段设置 `skport_proxy`，重启 bot 后生效。

```yaml
plugins:
  plugins.endfield:
    skport_proxy: "auto"
```

- `auto`（默认）读取运行 bot 的用户为 HTTPS 配置的系统代理。只使用指向 `127.0.0.1`、`localhost` 或 `::1`、带端口且不含用户名和密码的 HTTP(S) 代理。系统将该域名列为例外或没有匹配的代理时，直接连接。
- `direct` 强制直连。
- 需要指定代理时，填写可信的 HTTP(S) 地址，例如 `http://127.0.0.1:7890`。请替换为实际端口。

此设置只影响 `zonai.skport.com`。国服、Gryphline 通行证、抽卡和资源流水保持直连。遇到 SKPORT 404 时，请检查 bot 运行账号的代理设置、监听端口和直连例外。图片下载使用单独的 `otae.http_asset` 设置。

## 人机验证

国服短信绑定（以及明日方舟 `/ak 绑定` 的短信方式，两者共用同一套流程）触发鹰角风控时，
发送短信接口不直接下发验证码，而是返回 `status=1`、`msg=需要人机验证`，
并在 `data.captcha` 中返回极验 v3 参数 `{gt, challenge, success, new_captcha}`。此时处理步骤如下：

1. 机器人使用这组 `gt` / `challenge` 生成独立验证页（`otae_bot/hypergryph/captcha.py`），
   页面加载官方 `gt.0.5.0.js`，`api_server` 为 `api.geevisit.com`；页面不含手机号或账号信息。
2. 机器人将页面上传至临时文件托管服务，先尝试 0x0.st，失败后尝试 catbox 临时空间 litterbox，两处均只保留 1 小时。
   随后私聊发送“鹰角触发了人机验证。请用手机浏览器打开下面的链接，完成滑动验证后，
   把页面显示的一整行结果复制发回本对话（勿发给他人）。”并附上链接。
3. 用户在手机浏览器中完成滑动验证，页面显示一行 JSON
   `{"geetest_challenge":"…","geetest_validate":"…","geetest_seccode":"…"}`，可点击“复制结果”。
4. 用户将该行内容发回机器人（等待 180 秒）。解析器支持整行 JSON、`a=1&b=2` 形式、逐行 `键: 值`、
   全角符号与中文引号；三项缺少任意一项即提示缺失字段并结束本次绑定。
5. 机器人附带 `captcha` 重新发送短信请求，只传入以下三个键：
   `{"phone":"…","type":1,"captcha":{"geetest_challenge":"…","geetest_validate":"…","geetest_seccode":"…"}}`。
   发送成功后，用户按常规流程输入短信验证码。

重发后若鹰角仍要求验证，机器人再提供一轮验证（共两轮）；第三次仍要求验证则结束流程，提示稍后再试或改用 Token 绑定。
验证页上传失败时直接结束流程并给出相同建议，不会伪报短信已发出。
系统不接入付费打码，也不使用无头浏览器代为完成验证，每次均由用户本人完成。

## 选择角色

账号下只有一个角色时直接绑定。有多个角色时，机器人列出序号、昵称、服务器和 UID：

- 回复列表前面的**序号**，或直接回复列表里的**游戏 UID**，两者可以混用；
- 一次可以回复多个，用空格、逗号、顿号、分号等分隔，例如 `1、3`、`1 1095714689`、
  `UID 1095714689`；全角数字和 `1号`、`1.` 也能识别；
- 回复“全部”绑定列表中的所有角色。

若序号越界、UID 无法唯一匹配，或包含无法识别的内容，机器人会重新列出角色。连续 3 次选择无效才取消绑定。

## 取消与超时

每一步均可回复“取消”（或 `cancel`、`q`、`quit`）退出。各结束情况的提示如下：

| 情况 | 提示 |
| --- | --- |
| 用户回复“取消” | 已取消绑定。 |
| 等待回复超时 | 等待回复超时，绑定已取消；需要时请重新发送 /ef 绑定。 |
| 选择角色连续 3 次无效 | 连续 3 次未选中有效角色，绑定已取消；需要时请重新发送 /ef 绑定。 |

各步骤的等待时间：选择服务器和绑定方式 90 秒、手机号 90 秒、人机验证结果 180 秒、验证码 120 秒、
Token 150 秒、选择角色每次 120 秒。超时时 Entari 会先发送一条“等待超时”。

## 日志

### 步骤日志

绑定的每一步记一条 INFO 日志，前缀 `[endfield-bind]`，包含 QQ 号和步骤名，
不含手机号、验证码、Token、验证页链接或极验结果：

| step | 含义 |
| --- | --- |
| `start` | 开始绑定 |
| `region` | 已选服务器（`provider=cn`/`skport`） |
| `method` | 已选绑定方式（`token`/`sms`） |
| `send_code` / `code_sent` | 请求发送短信验证码 / 已发送 |
| `captcha_required` | 鹰角要求人机验证，`attempt=` 为第几次发短信请求（1～3） |
| `captcha_page_sent` / `captcha_received` | 验证页链接已发给用户 / 收到可解析的验证结果 |
| `verify` / `verified` | 校验验证码 / 校验通过 |
| `token_received` | 收到 Token |
| `roles` | 查到的角色数 |
| `select` / `select_invalid` | 选中的角色数 / 第几次输入无效 |
| `done` | 完成，含新增、更新和当前绑定总数 |
| `cancel` / `timeout` / `invalid` | 用户取消 / 等待超时 / 选择多次无效，`at=` 为所在步骤（人机验证为 `captcha`） |
| `abort` | 手机号、验证码格式不符或未识别的选项，`at=` 和 `reason=` 说明原因；人机验证为 `at=captcha`，`reason=upload`（验证页上传失败）/ `format`（结果无法识别）/ `rounds`（两轮后仍要验证） |
| `failed` | 官方接口报错，含 `operation` 和 `code` |

验证页上传另记 `[hg-captcha] page uploaded host=…` / `page upload failed host=… reason=…`，仅记录文件托管服务名与失败原因。

### `[message]` 日志脱敏

Entari 内置的 `record_message` 插件会将收到的每条消息写入 `[message]` 日志。
`otae_bot/pipeline/message_log.py` 在启动时为该日志添加脱敏规则：

- 所有消息中的大陆手机号显示为 `138****1234`；
- 绑定（以及小黑盒抽卡记录导入）对话进行期间，该用户发来的 4～8 位数字验证码显示为 `******`，
  16 个字符以上、形如 Token 的字符串显示为 `<已隐藏>`（发回的极验结果也因此被遮盖）；
- 序号、“取消”、10 位角色 UID 等其他内容照常记录，其他用户和对话结束后的消息不受影响。

插件的交互流程可使用 `otae_bot.pipeline.message_log.sensitive_input(user_id)`
包裹需要用户输入凭据的对话。
