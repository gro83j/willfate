# 测命工作室 Agents（本地版）

位置：`./agent`

## 你要的能力（已实现）

- 永久记忆：
  - 个人/情感记忆：`~/.willfate/memory_store\personal_memory.db`
  - 书籍知识库：`~/.willfate/memory_store\books.db`
  - 旧混合库兼容源：`~/.willfate/memory_store\memory.db`
- 混合检索：
  - 向量检索：本地哈希 TF-IDF 向量相似度
  - 无向量检索：关键词规则匹配检索
  - 融合排序：优先保留书籍证据（默认至少 3 条）
- 图片识别：支持排盘图片 OCR（RapidOCR / Tesseract 二选一自动探测）
- 书籍库常驻知识：`~/.willfate/books` 全量读入、分块、入库、可持续检索
- 人物思想与语言模型池：已接入心理学、东方哲学、西方哲学和精神哲学人物镜头；会根据语境与长期记忆选择 1-3 个合适模型辅助表达和解释。
- 风格偏好学习：当你反馈“喜欢荣格式语言”“别像尼采那么冲”“刚才这种说法太玄”等，系统会写入长期记忆，后续自动调优语言、思想侧重和输出方式。

## Agent 结构

- `Orchestrator`：统一调度
- `VisionAgent`：排盘图片 OCR
- `RetrieverAgent`：书籍与记忆的向量+关键词 混合检索
- `MemoryAgent`：会话、手工记忆、mem0/LangMem 风格抽取记忆持久化
- `ReasoningAgent`：按“证据优先”输出分析流程
- `UserContextPack`：每次回答前汇总结构化档案、心理画像、近期状态、偏好、情绪/关系模式和自我改进规则，避免把你当成泛用户。
- `TemporalGraphBridge`：Graphiti 风格时间事件层；未安装/未配置 Graphiti 时，先写本地 `graphiti\temporal_events.jsonl`。
- `QualityGate`：DeepEval 风格个性化质量门；未安装 DeepEval 时使用本地规则评分。
- `TraceAgent`：Langfuse 风格观测层；未安装/未配置 Langfuse 时写本地 `traces\ask_traces.jsonl`。
- `GraphV1`：Neo4j 图谱旁路层；负责主体隔离、Claim/Feedback/Evidence 钩子、清理入口和 smoke test。Neo4j 不可用时 fail-open，不影响主问答。

## 人物模型池与偏好调优

测命模式里的人物模型不是“附体表演”，而是解释镜头和语言调色板。命理判断仍以确定性排盘、书籍证据和历史事件反馈为先；人物模型只负责帮你换一种问题意识、表达节奏和行动建议。

当前内置的重点模型包括：

- 中国哲学：孔子、老子、庄子、孙子、王阳明等。
- 西方哲学：苏格拉底、柏拉图、亚里士多德、斯多葛系、康德、尼采、福柯、阿伦特、齐泽克、马基雅维利等。
- 心理学：荣格、弗洛伊德、拉康、阿德勒、弗兰克尔、卡尼曼、契克森米哈赖、马斯洛、罗杰斯、斯金纳等。
- 精神哲学：克里希那穆提、一行禅师、艾伦·沃茨、爱默生、约瑟夫·坎贝尔、乔丹·彼得森等。

可直接这样反馈，让系统记住：

```text
我喜欢荣格和庄子的语言，少一点张雪峰式直给。
刚才这种说法挺好，继续保留。
不要太玄，别像尼采那样冲，白话一点。
```

## 快速开始

```powershell
cd ./agent
.\adapters\codex\destiny-codex.ps1 stats
.\adapters\codex\destiny-codex.ps1 llm-health
.\adapters\codex\destiny-codex.ps1 personalization-health
.\adapters\codex\destiny-codex.ps1 context-pack -Query "我最近的工作状态和情绪模式"
```

默认入口是 Codex 直连脚本 `.\adapters\codex\destiny-codex.ps1`。OpenClaw 已不再作为本地依赖。

## 全局命令入口

已在 `~\.local\bin` 增加全局入口：

```powershell
mingli "看一下我2026年的事业和财运"
mingli ask "看一下我2026年的事业和财运"
mingli chat
mingli image "结合这张盘分析" "C:\path\chart.png"
mingli profile
mingli stats
mingli health
```

`mingli` 默认使用 `codex-local` 后端，也就是让本地测命 agent 自己调用 Codex CLI 完成推理。请从普通 PowerShell/cmd 终端运行正式 `ask/chat/image`，这样它就是完整独立 agent；如果在一个活跃 Codex 会话里误运行这些命令，包装脚本会拒绝启动嵌套 Codex。只有明确需要嵌套时才设置：

```powershell
$env:MINGLI_ALLOW_NESTED_CODEX='1'
```

## 常用命令

### 1) 全量入库书籍

```powershell
python .\studio_agent.py ingest-books
```

### 2) 问答（自动用书籍库+长期记忆）

```powershell
.\adapters\codex\destiny-codex.ps1 ask -Question "请给我这个命例的分析框架"
```

### 3) 带排盘图片问答

```powershell
.\adapters\codex\destiny-codex.ps1 ask-with-image -Question "结合这张盘分析" -Image "~/.willfate\images\sample.png"
```

### 4) 手工写入长期记忆

```powershell
.\adapters\codex\destiny-codex.ps1 remember -Text "某命例：..." -Tags "案例,婚恋"
```

### 5) 查看状态

```powershell
.\adapters\codex\destiny-codex.ps1 stats
```

### 6) 检查 OCR 可用性

```powershell
.\adapters\codex\destiny-codex.ps1 ocr-health
```

### 7) 检查 LLM 状态

```powershell
.\adapters\codex\destiny-codex.ps1 llm-health
```

### 8) 检查个性化与自进化栈

```powershell
.\adapters\codex\destiny-codex.ps1 personalization-health
.\adapters\codex\destiny-codex.ps1 context-pack -Query "最近状态、量化交易、情绪触发"
```

当前重方案分三层接入：

- Graphiti：`DESTINY_GRAPHITI_ENABLED=1` 时尝试启用；未安装或未配置图数据库时，事件先写入 `~/.willfate/memory_store\graphiti\temporal_events.jsonl`。
- DeepEval：`DESTINY_EVAL_ENABLED=true` 默认开启本地质量门；安装 `deepeval` 后会在健康信息中显示可用，当前仍保留本地规则作为稳定底线。
- Langfuse：`DESTINY_LANGFUSE_ENABLED=1` 且配置 Langfuse 凭据后尝试上报 trace；否则写入 `~/.willfate/memory_store\traces\ask_traces.jsonl`。

可选安装：

```powershell
pip install -r .\requirements-personalization.txt
```

注意：当前全局 Python 3.14 环境安装 `graphiti-core` 会把 `posthog` 升到 7.x；这对测命 agent 当前链路可用，但会让同一 Python 环境里的 `chromadb/openbb` 在 `pip check` 中报告旧约束冲突。若后续要重度使用 Chroma 或 OpenBB，建议为测命 agent 单独建 venv。

### 9) 查看外部校验源候选

```powershell
.\adapters\codex\destiny-codex.ps1 external-capabilities
```

当前外部源只作为候选或交叉校验源，不会静默替代本地 `bazi-analysis` 排盘事实。重点候选：

- Cantian Bazi MCP：`npx -y bazi-mcp`，八字四柱、农历、公历、起运、子时规则交叉校验。
- Ziwei MCP (Iztro)：`npx -y @iflow-mcp/wuunicorn-ziwei-mcp-server`，紫微斗数排盘、宫位和星曜事实源。
- Taibu MCP：`npx -y taibu-mcp`，综合术数工具表面，覆盖八字、紫微、六爻、梅花、奇门等。

### 10) 探测 MCP 连接健康

```powershell
.\adapters\codex\destiny-codex.ps1 mcp-health
```

如果需要临时禁用某个外部源，可设置对应环境变量为 `false`：

```powershell
$env:DESTINY_CANTIAN_BAZI_MCP='false'
$env:DESTINY_ZIWEI_MCP='false'
$env:DESTINY_TAIBU_MCP='false'
```

### 11) 生成当前时刻起局快照

当问题包含“奇门 / 大六壬 / 小六壬 / 梅花 / 星占 / 起局 / 起课 / 多术数”等关键词时，问答链会自动调用本机可用的 Taibu MCP，并把结构化起局事实注入解读 prompt。

也可以单独检查：

```powershell
.\adapters\codex\destiny-codex.ps1 divination-snapshot -Question "用本地现在时刻起局，看奇门、大六壬和星占"
```

当前接入工具：

- `qimen`：奇门遁甲九宫、九星、八门、八神、格局。
- `daliuren`：大六壬四课、三传、天地盘、课体。
- `xiaoliuren`：小六壬起课、推演链、落宫。
- `meihua`：梅花易数起卦、卦盘、体用。
- `astrology`：西方占星本命锚点与当前流运触发。

起局事实只作为事实层和工具层输入；正式解释仍必须区分“事实 / 推断 / 建议 / 不确定项”。

### 12) 跑本地评测集

```powershell
.\adapters\codex\destiny-codex.ps1 eval-set
```

评测集不会调用嵌套 Codex 或远端 LLM，只检查：

- 外部能力注册表是否包含 Cantian / Taibu / Ziwei。
- MCP stdio 握手与工具列表是否可用。
- Taibu 是否暴露 `qimen / daliuren / xiaoliuren / meihua / astrology`。
- 起局关键词是否会触发 divination snapshot 路由。
- 正式解盘 prompt 是否包含解释契约。
- 正式解读是否要求 `事实 / 推断 / 建议 / 不确定项`。
- 当前 profile 能否生成本地四柱，并用 Cantian/Taibu MCP 交叉校验。

### 13) 图数据库 V1 基础设施

图谱基础设施位于：

```text
./agent\graph
```

常用命令：

```powershell
.\adapters\codex\destiny-codex.ps1 graph-health
.\adapters\codex\destiny-codex.ps1 graph-init
.\adapters\codex\destiny-codex.ps1 graph-smoke
.\adapters\codex\destiny-codex.ps1 graph-cleanup-test-run -DryRun
.\adapters\codex\destiny-codex.ps1 subject-policy
```

Neo4j 默认连接：

```text
HTTP: http://localhost:7474
Bolt: bolt://localhost:7687
```

主体判定开关保存在 `graph\config\graph_config.json` 的 `neo4j.subject_routing_policy` 下。默认 `primary_default` 会把“客户、朋友”等词仍按用户本人请求处理；只有切到 `third_party_guarded` 后，才开启第三方判定：

```powershell
.\adapters\codex\destiny-codex.ps1 subject-policy -Mode primary_default -TestSubjects off
.\adapters\codex\destiny-codex.ps1 subject-policy -Mode third_party_guarded -TestSubjects off
```

本次 V1 已接入本地 SQLite + 稀疏 TF-IDF 图书库，只读使用：

```text
~/.willfate/memory_store\books.db
provider=sqlite_tfidf
vector_status=available
```

图书库接入仍遵守只读边界，不重新 chunk、不重建 embedding、不移动书籍文件。Neo4j 可用时，问答中的书籍引用会被映射为 `Claim -> Evidence -> Passage -> Book`；Neo4j 不可用时仅跳过图谱写入，不影响正常回答。

注意：本轮改造保持文件位置清洁，只在 `./agent` 下新增和修改。若后续需要改 C: 或 D: 上的全局入口、Docker 配置、Python venv 或系统服务，必须先单独确认。

## OCR 安装（可选）

```powershell
pip install -r .\requirements-optional.txt
```

若使用 `pytesseract`，需要系统安装 Tesseract 并配置到 PATH。
当前 Python 3.14 环境建议优先走 `pytesseract` 路线。
如果 `ocr-health` 显示 `tesseract_binary=false`，可在 Windows 执行：

```powershell
winget install --id UB-Mannheim.TesseractOCR -e
```

## LLM 配置（可选）

默认是 `codex-local`，会自动调用你本机的 `codex` 命令。  
默认模型为 `gpt-5.5`，推理力度为 `high`。

这个项目不会改动全局 `~/.codex/config.toml`，权限仅在每次子进程调用时传参控制：

- `-s workspace-write`
- `-a never`
- `-C ~/.willfate/memory_store`（仅在本 agent 记忆目录内作为工作区）

### Codex 本地调用（默认）

```powershell
$env:DESTINY_LLM_PROVIDER='codex-local'
$env:DESTINY_CODEX_MODEL='gpt-5.5'
$env:DESTINY_CODEX_FALLBACK_MODEL='gpt-5.5'
$env:DESTINY_CODEX_REASONING_EFFORT='high'
$env:DESTINY_LLM_TIMEOUT='90'
```

你也可以切换为其他 provider：

### OpenAI

```powershell
$env:DESTINY_LLM_PROVIDER='openai'
$env:OPENAI_API_KEY='你的key'
$env:OPENAI_MODEL='gpt-4.1-mini'
```

### Ollama（本地模型）

```powershell
$env:DESTINY_LLM_PROVIDER='ollama'
$env:OLLAMA_BASE_URL='http://127.0.0.1:11434'
$env:OLLAMA_MODEL='qwen2.5:14b'
```

## 关键存储路径

- 个人记忆数据库：`~/.willfate/memory_store\personal_memory.db`
- 书籍知识数据库：`~/.willfate/memory_store\books.db`
- 旧混合数据库：`~/.willfate/memory_store\memory.db`（保留兼容，不作为新默认写入目标）
- 快照：`~/.willfate/memory_store\snapshot.json`
- 书籍源：`~/.willfate/books`
- 会话日志：`~/.willfate/memory_store\logs\YYYY-MM-DD.log`
- 时间事件日志：`~/.willfate/memory_store\graphiti\temporal_events.jsonl`
- 个性化质量评分：`~/.willfate/memory_store\evals\personalization_eval.jsonl`
- 问答 trace：`~/.willfate/memory_store\traces\ask_traces.jsonl`
- 图谱基础设施：`./agent\graph`

## 会话日志机制

- 按日期自动落盘，每条 `ask/remember/startup/shutdown` 都会写入当日 `.log`。
- 每次 Agent 启动时，会自动读取“上一份日志文件”，生成摘要与关键词。
- 摘要会直接写回该日志文件顶部（同一文件内），方便后续快速定位内容。

## 说明

- 系统不会清空历史记忆，除非你手工删除数据库文件。
- 每次 `ask` 会永久保存原始用户问题与助手回复；同时额外抽取短小的个人记忆，例如偏好、情绪模式、关系上下文、触发因素、应对线索和事件摘要。
- 默认检索抽取后的个人记忆和必要的书籍证据，不把全部原始 `session_*` 流水直接塞进上下文，避免长期记忆越积越乱。
- 每次正式回答前都会构建 `UserContextPack`，把心理画像、当前状态、偏好、情绪/关系模式、自我改进规则注入 prompt。
- 每次正式回答后都会记录个性化评分和 trace；当你反馈“不够深入/不像了解我”时，可以用这些日志定位是召回、prompt 还是生成阶段的问题。
- `DESTINY_MEM0_ENABLED=1` 时会尝试把对话旁路写入已安装/已配置的 mem0；未安装 `mem0ai` 时本地抽取记忆仍然生效。
- 默认将书籍证据作为高优先级，确保工作时持续引用资料库知识。
