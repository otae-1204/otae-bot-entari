> 历史记录：本文保留当时的内容、数据与路径，文字表述已按现行规范修订；现状见 [终末地](../features/endfield.md)。

# End 缓存与查询修复：实施和实测报告

日期：2026-09-05。发布分支统一为 `refactor/project-architecture`，包含原 UI 代码预览、架构重构、上一轮查询优化和本轮缓存修复。没有推送新的修复分支，没有修改 `main`，没有将独立 UI 预览接入正式插件或重启生产 Bot。

后续分支整理：上述实现已合入 `main`，原开发分支已清理；独立 UI 预览已从主分支移除并以标签归档。本文保留当时的执行记录，当前分支说明见 [README](../../README.md#分支)。

本轮对照基线：`9d0b1bba8bc341e63b9d20038c4b6ea0fd6ada2d`。联网测速在实施工作区进行，原始报告保留当时的基线 HEAD 和 `dirty: true`；这些字段不表示实施代码等于基线。报告随实现一起提交，不能将本轮结果与上一轮不同基线的百分比直接相加。

## 结论与代价

同一账号的真实重复查询：账号状态约快 77%，基建约快 68%，养成统计约快 65%。影拓丰碑、战争回响和奖章进度的底层个人接口约快 83%–87%，主要是复用仍有效的签名凭据，**每次仍请求新的个人数据**。（v1.31 起 `card/detail` 同一凭据同一角色 60 秒内复用，仅进程内存、不落盘，见 [缓存与请求体系改造方案](cache_request_redesign_plan.md)“第四期落地记录”。）

不是所有场景都变快：

- 三类账号页冷缓存增加约 0.25–0.48 秒。首次解析、内存计量及公共图片持久化有成本。
- 上游缺失图片的装备详情/目录不再缓存不完整 PNG；相同缺图查询需要重新尝试并出图，本次热查询分别约 2.69 / 4.55 秒。不能把原来的“直接返回缺图缓存”作为等价的健康命中。
- 混合联网热查询约快 51%，但四组混合请求整批由 2.01 秒变为 2.40 秒，没有并发提速结论。
- 同样 14 类用例的单轮顺序回放，Python 峰值 RSS 693.92 → 732.59 MiB，增加 38.67 MiB（约 5.6%）；不包含 Chromium，也不代表长期生产内存。没有宣称总内存下降。

## 修复清单

| 项目 | 实施与验证 |
| --- | --- |
| C01 清理与在途任务 | 缓存发布绑定任务身份；按范围清理会隔离旧任务，新查询不再等待旧任务；磁盘发布同样校验清理代次。已有等待者允许完成，但不能覆盖新缓存。 |
| C02 取消与退出 | 调用者取消不取消共享下载、不造成重复下载；缓存持有任务并回收异常，退出取消并等待自有任务；共享 HTTP 生命周期覆盖事件循环退出。 |
| C03 失效依赖 | 全清理覆盖 HTTP/AKEData、名称映射、养成目录、挑战本地化、关卡/日历、图片、配装及账号成品图；图标清理覆盖对应图片和成品。派生数据的清理代次阻止旧请求回填。 |
| C04 统计 | 区分直接命中、等待合并、过期、容量淘汰、过大条目和失败；增加下载/解析/等待、磁盘命中和 304 诊断。清理时按命名空间重置诊断统计。 |
| C05 容量 | 公共 API / AKE 数据表 / 图片分别使用 8 / 64 / 24 MiB 内存预算；JSON 原文与解析树都计量，不再仅统计原始字节。详见下方容量边界。 |
| C06 请求共享 | AKEData 公开请求统一 URL、分钟版本参数、请求头和命名空间，减少重复取大表；实际请求头指纹隔离 Cookie/认证上下文，客户端 Auth 流绕过共享缓存。 |
| C07 解析复用 | JSON 首次解码一次；End 公共读取复用只读 dict/list 兼容树，默认通用接口仍返回独立可变副本；名称、养成、关卡和抽卡目录减少重复解析。 |
| C08 成品正确性 | 公共卡片保留渲染版本键；挑战图增加原始数据/身份/素材代次/本地化版本键；缺图或降级卡片不驻留。修复奖章分页高度处理的两个未定义函数调用。 |
| C09 账号图片复用 | 状态/基建/养成先获取新数据、完成权限和视图构建，再按完整视图哈希、角色/服务器、群聊/私聊、素材代次、渲染版本复用 PNG；只存内存，TTL 60 秒。 |
| C10 公共图片磁盘层 | 新增公共图片白名单 SQLite 缓存：256 MiB 图片内容、最多 4096 项、LRU、SHA-256 完整性校验、事务替换、清理代次；真实新进程命中验证通过。旧抽卡文件目录的边界见下文。 |
| C11 条件验证 | 磁盘图片过期后使用 ETag 或 Last-Modified，304 复用原内容；遵守原截止时间及 no-cache/private/no-store；真实上游 304 验证通过。没有扩大私人状态 TTL。 |
| C12 抽卡/流水 | 抽卡批量查重和事务 upsert，流水分类减少重复分配，抽卡公共元数据增加内存复用及图片过期/清理检查；个人查询复用有效凭据，认证失效仅刷新重试一次。完整同步、分页和备份语义保留。 |

默认通用 JSON 接口返回可变副本，而非将只读树强加给其他插件。只读树保留 `isinstance(dict/list)` 兼容性；普通修改会报错，确需修改时可使用默认接口或 `deepcopy`。

## 上一轮检测结果与本轮回归

保留 [上一轮公开测速报告](endfield_query_performance.md) 和四份原始报告。其中配装热查询 1.447 → 0.077 秒、装备候选冷查询 0.741 → 0.339 秒属于上一轮，不能冒充本轮新增收益。

| 检查 | 结果 |
| --- | --- |
| 上一轮完整 pytest | 839 通过、29 失败、3 跳过 |
| 本轮最终完整 pytest | 896 通过、0 失败、3 跳过；46 个子测试通过 |
| 本轮新增缓存/账号修复测试 | 28 项通过，覆盖取消、清理竞态、共享解析、权限隔离、磁盘过期/损坏、账号视图变化、凭据重试及事务回滚等 |
| 14 类公开查询固定数据回放 | 冷、热、四并发共 42 组跨版本输出比较全部一致 |
| 同一账号固定快照 | 状态/基建/养成，两版本各 3 冷 + 3 热，共 36 次输出 PNG 与 RGBA 哈希全部一致 |
| 离线视觉样例 | 基线的 4 张干员/武器疏密样例与实现逐字节一致；关卡视觉和分页检查亦通过 |
| 代码检查 | End 与本轮基础设施/脚本的 Ruff 致命错误检查、编译和 diff 空白检查通过 |

原有 29 个失败并非 29 个业务缺陷：大多是旧的 `fetch_many` mock、旧素材地址/帮助图尺寸、缺少 manifest 的假客户端、Windows 可选字体、硬编码时区和过时的视觉基准；逐项更新测试契约，保持业务行为不变。共享 HTTP 的跨事件循环关闭错误属于真实运行时缺陷，已修复。

视觉基准由**未修改的 9d0b1bb** 离线生成，再与本轮输出逐字节比对后存为测试 fixture；没有放宽原有 12 位感知哈希距离 / 6% 像素误差阈值，也没有更改页面尺寸或隐藏字段。测试现在隔离远程图片波动。

本轮未修复 End 范围以外遗留的 `BuildImage` / `Match` / Steam 元数据等 F821 问题，因此不宣称整个仓库所有 Ruff 规则全部通过。3 个既有跳过项保持不变。

## 账号真实联网实测

使用用户授权的本人账号、同一台机器，基线与实现顺序运行。每个页面 3 冷 + 3 热；以下为中位数，单位秒。冷缓存清空 HTTP/派生数据/成品图，但浏览器及连接可以预热，并非从零启动 Bot。

| 页面 | 冷缓存：前 → 后 | 重复查询：前 → 后 | 重复查询耗时减少 |
| --- | ---: | ---: | ---: |
| 账号状态 | 3.794 → 4.272 | 2.094 → 0.479 | 77.1% |
| 基建 | 2.431 → 2.680 | 1.001 → 0.319 | 68.2% |
| 养成统计 | 3.380 → 3.697 | 1.335 → 0.469 | 64.9% |

每次热查询仍调用档案接口；状态页还取最新余额。只有最终视图完全相同时才复用 PNG；数据变化、角色或显示范围变化均重新绘制。

以下是底层个人查询方法各连续 3 次的中位数，**不包含完整挑战页面的本地化、渲染或 QQ 发送**，也不使用挑战处理器原有的 60 秒响应缓存：

| 个人接口 | 优化前 | 优化后 | 耗时减少 |
| --- | ---: | ---: | ---: |
| 影拓丰碑记录 | 1.801 s | 0.228 s | 87.4% |
| 战争回响记录 | 2.025 s | 0.344 s | 83.0% |
| 奖章进度原始档案 | 2.127 s | 0.346 s | 83.8% |

沿用现有认证有效期与并发授权保护；只减少不必要的强制换签。认证失效刷新一次，非认证业务错误不循环重试，国服/国际服头部和角色选择保留。

### 抽卡与流水

以官方当前可返回的完整范围采集：452 条抽卡记录（原 90 天窗口，失败流为 0），737 条流水。采集分别用时 4.762 / 5.583 秒，**这是单次采集，不是完整同步的前后提速对照**。

对完全相同的记录在内存 SQLite / 本地聚合上各测 3 次：

| 本地处理 | 优化前 | 优化后 | 耗时减少 |
| --- | ---: | ---: | ---: |
| 首次写入 452 条抽卡 | 3.302 ms | 2.299 ms | 30.4% |
| 重复 upsert 452 条 | 3.899 ms | 2.898 ms | 25.7% |
| 聚合 737 条流水 | 0.806 ms | 0.588 ms | 27.0% |

处理结果签名相同；改善量为毫秒，网络分页仍是同步的主要耗时。没有改为仅拉增量来伪造完整同步提速，没有缩小页数或关闭备份。

### 固定账号快照（不含私人网络时间）

账号完整响应仅在内存/子进程 stdin 传递，公开素材使用同一录制回放。重复渲染管线：

- 状态页为 1496.3 → 6.29 ms。
- 基建页为 685.6 → 2.19 ms。
- 养成页为 1020.6 → 11.85 ms。

这些数值证明省掉了重复绘制，但**不是实际账号查询端到端延迟**。该模式的首次渲染分别 2.027 → 2.702、1.127 → 1.485、1.743 → 2.323 秒，同样存在首次额外成本。

## 公开查询真实联网实测

各用例冷 3 次、热 5 次、四并发 2 批，中位数，单位秒；“四并发”为四个相同查询全部完成，HTTP 可热、业务/图片缓存冷。不包含 QQ 传输、用户输入等待和进程启动。

| 用例 | 冷缓存：前 → 后 | 热缓存：前 → 后 | 四并发整批：前 → 后 |
| --- | ---: | ---: | ---: |
| 装备名称候选 | 0.311 → 0.366 | 0.012 → 0.011 | 0.046 → 0.043 |
| 武器关联 | 0.124 → 0.242 | 0.00082 → 0.00017 | 0.030 → 0.074 |
| 配装 | 2.563 → 3.093 | 0.076 → 0.067 | 0.950 → 0.911 |
| 干员详情 | 19.851 → 20.773 | 0.00030 → 0.00033 | 3.640 → 3.443 |
| 武器详情 | 2.135 → 1.835 | 0.00032 → 0.00032 | 0.717 → 1.227 |
| 装备详情（缺图） | 3.724 → 3.671 | 0.00033 → 2.689 | 2.692 → 2.747 |
| 干员目录 | 2.910 → 2.976 | 0.00031 → 0.00034 | 2.138 → 2.132 |
| 武器目录 | 5.057 → 5.332 | 0.00035 → 0.00032 | 3.743 → 3.772 |
| 装备目录（缺图） | 8.956 → 8.307 | 0.00032 → 4.551 | 6.675 → 4.729 |
| 关卡目录 | 2.017 → 2.061 | 0.00034 → 0.00033 | 0.759 → 0.695 |
| 关卡详情 | 2.498 → 3.009 | 0.003 → 0.003 | 0.906 → 2.489 |
| 版本日历 | 3.744 → 3.190 | 1.100 → 1.089 | 5.119 → 5.110 |
| 奖章公开数据 | 1.408 → 1.401 | 0.071 → 0.003 | 0.286 → 0.010 |

素材完整的卡片原本就能直接返回 PNG，亚毫秒差异不具有可靠提速意义。奖章公开数据热读取约减少 96.5%，主要来自共享表和免重复 JSON 解析，不能将其视为完整奖章页面的耗时。

### 混合负载、失败样本与内存

每组混合查询同时运行配装、武器关联、奖章公开数据、关卡目录；四组即 16 个业务子任务。

- 完整联网样本耗时为冷缓存 3.757 → 3.309 秒，热缓存 157.9 → 76.8 ms；四组整批为 2.011 → 2.400 秒。
- 基线混合冷请求 31 次；实现完整样本为 30 / 29 / 29 次，响应字节约从 28 MB 降至 16 MB，避免重复下载大表。
- 后续 mixed-only 联网复测在 FZ Wiki 超时处中止，报告保留部分样本和错误，不计算失败轮的中位数、不替换为 0。
- 初轮干员目录遇到 FZ 超时，表中使用单独完整复测；初轮基线关卡脚本误用了 `item.key`，已改为 `stage_key` 并完整重测该项。原始错误报告均保留。
- 两版本顺序执行同样 14 类公开回放，各 1 冷、1 热、1 批四并发，42 组输出一致。奖章比对只排除本地采集时间 `fetched_at`，没有排除源数据字段。
- 上述全回放 Python 峰值 RSS 693.92 → 732.59 MiB；只是一轮相同工作负载的高水位，不含 Chromium、不能当作生产总上限。实时 mixed-only 复测失败，未拿不同用例组合的 RSS 混做前后对照。
- 分池和解析树计量可能使小 API 条目更早被淘汰：全回放末尾 mixed 热查询出现基线 0 / 实现 4 次公开请求；不能承诺每种负载的请求数量都减少。

小样本联网测试受 CDN、限流和上游实时更新影响，不给出“全插件平均提速”或统计显著性承诺。长时间驻留、真实多用户混合负载、QQ 端到端、签到/绑定/导入写操作没有实测；这些功能依赖自动化回归，本轮没有用账号执行写操作。

## 公共缓存跨进程验证及容量

对一张真实 AKEData 公共图片，在临时缓存目录中启动三个独立进程：

| 阶段 | 实际 HTTP | 内容 |
| --- | --- | --- |
| 首次读取 | 200，下载一次 | 160,336 字节 |
| 新进程、磁盘仍新鲜 | 0 次请求 | 完全相同 |
| 仅将临时缓存时间改为过期后再启动 | 304，条件校验 | 完全相同 |

这项探针只用于确认行为，运行时也有回归测试负载，不以其单次耗时计算性能百分比。自动化另测 no-store/private、隐式 Cookie/Auth、原截止时间不续期、坏哈希删除、容量淘汰和清理期间旧请求不可回填。

默认设置（MiB；缓存与请求体系改造第一期后的值，见 [cache_request_redesign_plan.md](cache_request_redesign_plan.md)）：

| 配置 | 默认 | 作用 |
| --- | ---: | --- |
| `OTAE_HTTP_API_CACHE_MIB` | 8 | API 原文与解析结果 |
| `OTAE_HTTP_TABLE_CACHE_MIB` | 64 | AKEData 表原文与解析结果（I18nTextTable_CN 除外） |
| `OTAE_HTTP_I18N_CACHE_MIB` | 64 | 当前版本 I18nTextTable_CN 的常驻槽，只放一条（实际约 45 MiB） |
| `OTAE_HTTP_ASSET_CACHE_MIB` | 64 | HTTP 图片字节（小图池；第一期前为 24） |
| `OTAE_HTTP_ASSET_LARGE_ENTRY_KIB` | 1024 | 超过它且磁盘有副本的图（立绘、横幅）不进内存池，命中时直接读磁盘 |
| `OTAE_PUBLIC_IMAGE_CACHE_MIB` | 256 | 磁盘公共图片内容；设 0 可关闭 |
| `OTAE_PUBLIC_IMAGE_CACHE_PATH` | `data/cache/public-images-v1.sqlite3` | 可丢弃的公共图片缓存位置 |

素材请求的超时、重试、按主机熔断、整卡截止时间与可选代理见 [http_asset_lane.md](../development/http_asset_lane.md)（`OTAE_HTTP_ASSET_*`）。

内存四池预算上限合计 200 MiB（常驻约 8 + 64 + 45 + 64 ≈ 180 MiB），不包括其他业务/PNG 缓存、仍被派生对象引用的源树、在途响应、Python 分配器与浏览器；第一期前是三池 96 MiB。成品图缓存（账号页、挑战页、配装、资料卡）TTL 为 30 分钟。磁盘 256 MiB 限制的是图片内容，SQLite 索引/WAL 有额外开销；每行的元数据（不含正文）另在进程内存里有一份索引，4096 行约 1 MiB。旧抽卡图片目录暂未整体迁移到这个磁盘预算：本轮增加了 TTL、清理标记和派生图源时间检查，但**不能宣称所有历史缓存文件已统一限容**。

磁盘白名单只接受指定公共 HTTPS 图片路径，拒绝带查询参数/认证头和私人 API；保存哈希键、图片和公共验证器，不保存请求 URL、账号标识、Token、Cookie、档案 JSON 或私人 PNG。官方个人数据只用于当前内存查询；程序自身已有加密账号存储机制未改动。

## 原始报告与复测

所有原始数据位于 [benchmarks/endfield-cache-and-query](benchmarks/endfield-cache-and-query)：

- [账号联网、固定快照与记录处理](benchmarks/endfield-cache-and-query/account-readonly.json)。
- [公开基线联网](benchmarks/endfield-cache-and-query/public-before-live.json)、[关卡基线更正重测](benchmarks/endfield-cache-and-query/stage-before-live-corrected.json)。
- [公开实现联网](benchmarks/endfield-cache-and-query/public-after-live.json)、[混合与干员目录完整复测](benchmarks/endfield-cache-and-query/public-after-live-retry.json)。
- [混合基线](benchmarks/endfield-cache-and-query/mixed-before-live.json)、[后续超时的原始复测](benchmarks/endfield-cache-and-query/mixed-after-live-timeout.json)。
- [同数据基线回放](benchmarks/endfield-cache-and-query/public-before-replay.json)、[同数据实现回放](benchmarks/endfield-cache-and-query/public-after-replay.json)。
- [跨进程与实际 304 验证](benchmarks/endfield-cache-and-query/public-cache-lifecycle.json)、[回归/一致性摘要](benchmarks/endfield-cache-and-query/validation.json)。

账号报告的 `before_live/after_live` 没有装载公开网络计数包装器，其 `http_calls: 0` **不是零网络请求**；以 `account_data_reads` 核对每轮私人读取，耗时为实际联网值。固定快照只比较 `before_replay` 与 `after`，不能拿联网录制的 `before` 对回放 `after` 算提速。

公开回放文件只含指标/摘要，不随仓库提交完整第三方文章和素材；私人响应、身份标识、凭据或私人图片也不提交。再次测量应当重新录制公开数据，而非期待上游哈希永远不变。

在安装依赖与 Playwright Chromium 的环境中运行。以下命令比较当前 `main` 与历史基线，不用于复现本文缓存修复版本的原始耗时：

```bash
git fetch origin
git switch main
git pull --ff-only origin main
git worktree add --detach ../otae-endfield-cache-before 9d0b1bba8bc341e63b9d20038c4b6ea0fd6ada2d

python -m pytest -q
python scripts/check_endfield_public_cache.py --output output/public-cache-check.json

python scripts/benchmark_endfield_queries.py --repo ../otae-endfield-cache-before --mode record --cases equipment_search,weapon_relations,loadout,operator_card,weapon_card,equipment_card,operator_catalog,weapon_catalog,equipment_catalog,stage_catalog,stage_card,calendar,medals_data,mixed --output output/cache-before-live.json
python scripts/benchmark_endfield_queries.py --mode live --cases equipment_search,weapon_relations,loadout,operator_card,weapon_card,equipment_card,operator_catalog,weapon_catalog,equipment_catalog,stage_catalog,stage_card,calendar,medals_data,mixed --output output/cache-after-live.json

python scripts/benchmark_endfield_queries.py --repo ../otae-endfield-cache-before --mode replay --cases mixed --output output/cache-before-replay.json
python scripts/benchmark_endfield_queries.py --mode replay --cases mixed --output output/cache-after-replay.json

python scripts/benchmark_endfield_account_cache.py --baseline ../otae-endfield-cache-before --runs 3 --history --output output/account-cache-report.json
```

这些命令应顺序运行，不要与 pytest 或另一份基准同时测 CPU。账号脚本在终端无回显输入凭据，不把凭据放命令参数、环境变量或文件；使用临时工作目录、内存账号库及替换后的发送出口，不访问生产数据库或发送消息。`--history` 会查询官方可用完整记录，不改变账号状态。不同机器的绝对时延应以本机复测为准。
