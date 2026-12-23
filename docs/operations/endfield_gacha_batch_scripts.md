# 终末地寻访批量脚本使用说明

本文说明两个配合本地账号库 `data/endfield/endfield.db` 使用的独立脚本：

| 脚本 | 用途 | 是否需要凭据密钥 | 是否联网 |
|---|---|---|---|
| `scripts/endfield/export_endfield_gacha_history.py` | 批量导出**已授权用户**的完整寻访历史到 JSON | 需要 `ENDFIELD_CREDENTIAL_KEY` | 是（调用官方接口） |
| `scripts/endfield/aggregate_endfield_gacha_stats.py` | 聚合已授权用户的**实测出率**并与官方概率公示对比 | 不需要 | 否（只读本地库） |

## 关于数据范围（重要）

这两个脚本只处理**主动在 bot 内绑定/导入过的用户**，凭据由用户自己授权、加密存放在本地库。

- 单个玩家的寻访与抽卡历史在协议层不对第三方开放：抽卡接口需要 u8 token，而 u8 token 只能由该账号本人的鹰角通行证换取。因此**无法**遍历“森空岛全站用户”抓取抽卡历史；这并非脚本限制，而是接口本身未提供入口。
- “全服实测出率”同理没有公开聚合源。社区里的寻访统计工具（`bhaoo/endfield-gacha`、`ef-gacha.mogujun.icu`、`end.shallow.ink`、`endfieldtools.dev`、`prydwen.gg`）**都是导入个人 token 记录的个人分析器**，不提供跨玩家聚合。
- 唯一真正公开、无需账号、全服级的“卡池 UP + 概率 + 保底”来源是**官方概率公示**（理论概率，非实测），已作为对比基线内置进聚合脚本。

因此 `aggregate` 脚本给出的是**社区实测**（你已授权用户范围内），不是全服实测；样本随绑定与导入用户增长而扩大。

## 前置准备

1. Python 环境使用仓库下的虚拟环境 `./.venv`。
2. `export` 脚本在仓库根目录运行，与 bot 同样读取 `entari.yml` 和 `.env`，共用 bot 绑定功能的解密密钥（存放于 `.env`，由 `plugins.endfield.credential_key` 引用）：

   ```ini
   ENDFIELD_CREDENTIAL_KEY=<Base64 编码的 32 字节密钥>
   ```

   未配置时 `export` 会以退出码 `2` 提示；`aggregate` 不需要该密钥。

## 一、批量导出寻访历史

脚本对库中每份鹰角通行证凭据，先调用 SDK 的 `GET /account/binding/v1/binding_list` 展开该通行证下**全部**终末地 uid（不限于手动绑定的角色），再逐个 uid 换取 u8 token，将五条角色池（特许、特殊、基础、启程、重构寻访，另按接口目录动态追加）与武器池的记录全量翻页导出。记录中包含 `pool_version`（复刻期号，接口未返回时为 0）。

```powershell
# 导出全部已授权用户
.\.venv\Scripts\python.exe scripts\endfield\export_endfield_gacha_history.py

# 只导出指定 QQ（可重复 --qq）
.\.venv\Scripts\python.exe scripts\endfield\export_endfield_gacha_history.py --qq 2461673400 --qq 2490675469
```

### 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--db` | `data/endfield/endfield.db` | 账号数据库路径 |
| `--output` | `output/endfield_gacha_history` | JSON 导出目录 |
| `--qq` | 全部 | 只导出指定 QQ 用户，可重复 |
| `--concurrency` | `2` | 并发导出的角色数量（控制请求频率） |
| `--delay` | `0.2` | 同一角色翻页之间的间隔秒数 |
| `--timeout` | `25.0` | 单次 HTTP 请求超时秒数 |

### 输出

`output/endfield_gacha_history/` 下：

- `<qq>_<roleId>.json` 保存单角色数据，含角色信息、武器卡池表、按 stream 分组的完整记录、`complete` 标志与逐条错误。
- `index.json` 保存本次导出汇总（凭据数、角色数、总记录数、每角色摘要、失败列表）。

脚本不写回 `endfield.db`，可重复运行。**token 不会出现在任何输出文件中。**

### 退出码

| 码 | 含义 |
|---|---|
| `0` | 全部成功 |
| `1` | 有角色失败，或没有可导出的用户 |
| `2` | 数据库不存在，或未配置 `ENDFIELD_CREDENTIAL_KEY` |

## 二、聚合实测出率并对比公示

脚本只读取本地库（`gacha_records` + 小黑盒导入 `xhh_gacha_*`），跨全部角色合并，按**角色池 / 武器池**分别统计，输出匿名聚合。不需要联网，也不解密任何凭据。

```powershell
.\.venv\Scripts\python.exe scripts\endfield\aggregate_endfield_gacha_stats.py
```

Windows 终端若显示中文乱码，可先切换 UTF-8 代码页（不影响写出的 JSON，文件始终为 UTF-8）：

```powershell
chcp 65001 > $null; .\.venv\Scripts\python.exe scripts\endfield\aggregate_endfield_gacha_stats.py
```

### 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `--db` | `data/endfield/endfield.db` | 账号数据库路径 |
| `--output` | `output/endfield_gacha_stats/aggregate.json` | JSON 输出路径 |

### 指标口径

- **六星综合出率** = 六星数 / 付费抽数，附 95% Wilson 置信区间；免费十连不计入付费出率，单列 `free_pulls`。
- **平均保底** = 相邻两个六星之间的付费抽数；每个池族第一个六星是左删失（本机记录可能不完整），单独计数 `left_censored_first_six`，不计入平均值。
- **保底/池族判定**（特许一条共享链、重构寻访另一条共享链、基础寻访一条、特殊 / 启程按池隔离；武器按单条流）直接复用 `plugins/endfield/gacha/pools.py` 的池类型注册表，与 `plugins/endfield/gacha/service.py` 同一口径。
- **歪率 `miss_up`** 仅统计自**小黑盒导入**（官方 `gacha_records` 不含 UP 归属），输出中标记 `"source": "xhh"`；统计范围为有 UP 判定的角色池（特许、重构）。

### 对比基线（官方概率公示，理论值）

| 池 | 6★ 基础 | 6★ 综合（含保底） | UP | 硬保底 | 大保底 |
|---|---|---|---|---|---|
| 角色 | 0.8% | 2.04%–2.27% | 0.4%（六星里 50% 为 UP） | 80 抽 | 120 抽必出 UP |
| 武器 | 4.0% | 5.36%–6.22% | 1.0% | 80 抽 | — |

> **注意**：`0.8% / 4.0%` 是**基础概率，不含保底**。真实付费抽含保底机制，实测出率应对照**综合概率**（角色约 2%、武器约 5–6%），直接将实测出率与 0.8% 比较属于常见误读。脚本的 `comparison.notes` 中已明确标注这一点。

### 输出

脚本将匿名聚合结果写入 `output/endfield_gacha_stats/aggregate.json`，仅包含计数与比率，**不含 role_id / QQ / 昵称**，同时在终端打印速览表。

## 注意事项

- `output/` 已在 `.gitignore` 中，导出结果不会入库；寻访明细含玩家数据，不要外传。
- 两个脚本都通过合成包按需加载 `plugins/endfield` 下的模块，不会触发 bot 主入口；正常运行不影响线上 bot 进程与数据库（`aggregate` 只读，`export` 不写库）。
