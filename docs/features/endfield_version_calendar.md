# Endfield 版本日历

`/ef 版本日历`（别名 `日历`）仅发送终末地官网当前展示的简体中文版本日历，输出宽 1080 的 PNG。

## 生成链路

```text
终末地官网首页
  -> 当前 Next.js layout 构建文件
  -> 定位简中 calendar.title / timeline / content
  -> 校验官方 CDN、MIME、尺寸和文件体积
  -> HTML/CSS 按原始比例拼合
  -> Chromium（Playwright）截图
  -> PNG
```

资源文件名随官网发布变化，程序不保存固定 URL，也不在仓库内存储官方整图。官网更新首页日历后，缓存过期即自动更新；出图结果按三张素材 URL 的摘要（`revision`）缓存。

## 文件

- `plugins/endfield/calendar/official.py` 从官网当前构建发现三张简中日历素材，限定 `web.hycdn.cn` 官方 CDN，并校验类型、尺寸和体积。
- `plugins/endfield/calendar/official_draw.py` 按原始比例拼接标题、日期轴和正文，交由共享浏览器截图。
- `plugins/endfield/calendar/handlers.py` 获取官网日历并按 `revision` 缓存出图结果。

## 失败

该功能不设降级版本。官网首页或 layout 构建文件获取失败、官网改版导致未找到简中映射，或素材类型、尺寸、体积异常时，`official.py` 抛出 `OfficialCalendarDiscoveryError`，指令回复“版本日历数据暂不可用，请稍后再试”；截图等其他环节失败时回复“版本日历图生成失败，请稍后再试”。程序不会将错误页面作为图片发送。

## 自绘日历已删除

仓库原先另有一份 AkeData 驱动的自绘日历（`calendar/akedata.py`、`calendar/draw.py`、`assets/calendar/current.json`），按仓库所有者决定已整体删除。后续如需自绘日历，再基于 AkeData 单独重新实现。
