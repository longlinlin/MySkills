# code2flowchart — 使用指南 / Usage Guide

## 概述 / Overview

code2flowchart 专注 C/C++ 代码转流程图，以及按需的单元测试、接口与时序集成测试设计。函数详细设计（DD）仍是可选辅助输出，不是必经流程。

以下命令从仓库根目录运行。安装到其他位置时，以实际技能目录定位脚本；默认输出位于技能自身的 `output/`，而不是运行命令时的工作目录。C/C++ 是当前支持的输入语言，其他语言文件仅为未实现的接口草稿。

## 快速开始 / Quick Start

### 1. 基础流程图转换

```bash
python code2flowchart/scripts/code2flowchart.py source.c --function target_func
```

默认产出：`code2flowchart/output/<function>/<function>.drawio`。用 `-o output` 指定项目输出目录。

需要对照三种格式时，一次生成同一张控制流图的 draw.io、Mermaid 和 PlantUML 源文件：

```bash
python code2flowchart/scripts/code2flowchart.py source.c --function target_func -o output --mermaid --plantuml --validate
```

生成文本图不需要安装渲染器。实际预览和检查见[本机渲染说明](references/flowchart-conventions.md#多格式产物与本机渲染)。遇到条件编译警告，请先核实目标硬件配置。

#### 本地布局评分

默认直连按节点边界控制行距，普通相邻行的空白最多 50 个绘图单位；多路合流和错行分支允许留出走线空间。紧凑布局不依赖模型。可用已有的合成 C 函数训练一个本地线性排序器，辅助比较分支列距、合流折点和循环退出方向。

准备 UTF-8 文件 `samples.json`，内容为字符串数组，每项一个完整函数。应覆盖多种控制结构，训练集和验收函数分开。格式示例：

```json
["int f(int n){if(n<0)return -1; if(n>5)return 1; return 0;}",
 "int g(int n){while(n){if(n==2)break; n--;} return n;}"]
```

```bash
python code2flowchart/scripts/train_layout.py samples.json -o code2flowchart/output/layout-model.json
python code2flowchart/scripts/code2flowchart.py source.c --function target_func --layout-model code2flowchart/output/layout-model.json -o output --validate
python code2flowchart/scripts/validate.py output/target_func/target_func.drawio --strict
```

训练只解析文本，不编译或运行输入。用几何规则自动标注同一函数的排版优劣，训练成对排序权重，不微调大模型。脚本报告解析失败的样本编号和有效比较对数，权重 JSON 不含源码。可用不带模型的同一命令另存一份基准图，比较严格校验结果、编号、路径和原生渲染图。模型只适用于单函数直连图，不能与 `--joined` 同用。任一项节点重叠、穿框、交叉、共用长竖线或分支拥挤计数高于原图的候选均被淘汰。评分不能代替源码核对或标签目视检查；Mermaid 和 PlantUML 自行排版。

配合 `--auto-layout` 会在临时目录逐个导出和检查候选的 draw.io XML 与内置 SVG，根据告警、穿框、交叉、标签冲突、折返和线长选图。最终保存 `.svg` 与 `.layout.json`，其中 `selected` 是从 0 开始的候选下标。没有权重文件时按固定规则比较。V2 评分器兼容旧权重，新增指标仍做硬性检查。文字碰撞按估算宽度检查，不等于 draw.io 原生渲染保证，交付前仍需检查最终 PNG。

### 路径单测

以下以单函数 `clamp_value` 和 VectorCAST 环境中的实际单元名 `clamp` 为例。示例中两次使用相同的项目编号、源文件和预处理配置。不同模块分别生成时使用不同前缀。

```bash
python code2flowchart/scripts/code2flowchart.py clamp.cpp --function clamp_value --auto-layout --validate --vcast-unit clamp --project-prefix DEMO -o output
python code2flowchart/scripts/code2flowchart.py clamp.cpp --function clamp_value --auto-layout --validate --vcast-unit clamp --project-prefix DEMO --ut-cases reviewed.json -o output
```

1. 第一条命令同时启用路径、分析和 UT。核对 `.paths.md`、`.analysis.json` 的 `paths_truncated` 和宏信息。每个循环默认展开一次回边，可用 `--loop-unroll 3` 等调整至 0..32，默认最多 200 条完整 Start 到 End 路径；无完整出口的任务不能人为添加 End 路径。真实任务入口可用 `--function commtest --self-task-handle testTaskHandle` 明确当前任务句柄。普通未知句柄不表示本函数退出。
2. 以 `.ut.template.json` 为基础单独维护 `reviewed.json`。填写 `header`（例如 `clamp.h`）。逐项确认 `cases` 内的 `inputs`（例如 `{"n":-2}`）、`expected`（例如 `-1`），确认可行后才将该项 `reviewed` 改为 `true`。保留源码哈希、函数、条件、路径和用例编号、边序列。源码或编号变化后重新核对，不能沿用旧映射。没有准备的记录可以删去，生成器仍会保留草稿。勿在生成的模板内维护已审用例。
3. 第二条命令生成对应的 `.ut.cpp` 和 `.tst`。未确认项保持 GTest 跳过和 VectorCAST 注释；`.ut.c` 仍是 Unity 草稿。自动绑定只支持简单函数名、按值整数参数及整数返回值（假设项目 int 为 32 位，或显式 8/16/32 位定宽类型）。字节指针、整数成员结构体、全局状态和有序依赖可改用[场景夹具生成器](references/ut-evidence-and-fixtures.md)。浮点和复杂结构需专用夹具。C 头文件需提供正确的 C++ 链接声明。
4. 静态依赖仅在复核过的单函数快照中隔离，不要直接去掉生产文件的 `static`。需要验证行为断言时，按[定点变异](references/ut-evidence-and-fixtures.md#定点变异)运行 `ut_mutation.py`，将未检出的变异回溯至用例输入和断言。
5. 需要验证实际路径时，`trace` 可填 `{"reset":"trace_reset","read":"trace_edges"}`。由测试工程提供复位函数和返回以短横线连接的实测边号的 `const char* trace_edges()`，被测函数实际分支须有对应插桩。用 GoogleTest 编译运行并传 `--gtest_output=xml:results.xml`。核对 `path_id`、`expected_edges` 和 `observed_edges`。未设置 trace 时仅报告实际执行的行为断言，不推断路径覆盖。
6. VectorCAST 脚本把路径写入 TEST.NOTES，参数和返回值写入 TEST.VALUE 和 TEST.EXPECTED。按实际项目的单元、子程序及参数名复核，在对应环境导入、执行并归档报告。脚本不自动加载工程或测量覆盖率。

### 2. 生成全部产物（包含 DD 和 UT）

```bash
python code2flowchart/scripts/code2flowchart.py source.c \
    --function target_func \
    --all \
    --project-prefix SWDD_MODULE
```

| flag | 说明 |
|------|------|
| `--all` | 生成 draw.io、Mermaid、PlantUML、预览、路径、报告、分析、DD/UT，并做结构校验 |
| `--dd` | 生成详细设计文档 `.dd.md` |
| `--ut` | 生成单元测试文档+骨架代码 `.ut.md` `.ut.cpp` `.ut.c` |
| `--project-prefix` | 设置 Function ID 前缀，如 `SWDD_CHARGE` |

只需要流程图时，优先使用 `--svg --validate`，不必生成 DD/UT。`--preview` 和 `--all` 都需要 Pillow；缺少依赖时返回非零退出码，不再生成空白 PNG 占位图，已写出的 `.drawio` 和 SVG 保留。已有同名 PNG 不会被覆盖，也不能当作本轮成功输出。

### 条件编译

源码中存在 `#if/#ifdef/#elif` 时，需明确选择编译配置。例如：

```bash
python code2flowchart/scripts/code2flowchart.py source.c --function target_func --define ENABLED --undef LEGACY
```

可重复传入 `--define NAME` 和 `--undef NAME`。目前只识别常量条件及 `defined(...)` 与 `!`、`&&`、`||` 的组合；宏数值比较、头文件提供的未知宏等情况请先用项目编译器预处理源码。无法确定活动分支时转换器会报错，不生成混合两个配置的流程图。`--validate`、`--dd` 或 `--ut` 的执行步骤失败时，命令返回非零退出码。

## 在 Claude Code 中使用 / Using in Claude Code

直接粘贴 C/C++ 函数代码，说：

```
把这个函数转成流程图
```

代理会自动：
1. 保存代码 → 运行 `code2flowchart.py --svg --validate`
2. 严格校验 `.drawio`（`validate.py --strict`，错误和警告均需处理）
3. 视觉自查有效的 PNG 预览或浏览器渲染后的 SVG（7项缺陷检查），不得把未渲染的 XML 校验当作视觉检查
4. 展示结果，收集反馈（最多 5 轮）

### 生成后自动自检

生成或修改图后，使用本 skill 的 AI 必须继续读取[自检规则](references/flowchart-self-check.md)，执行源码核对和 `validate.py --strict`。具备视觉能力时实际查看最新渲染图，特别检查循环、提前返回与 End 上方合流；没有视觉能力或无法渲染时明确标记跳过。

检查结果保存在图旁的 `<basename>.self-check.md`，区分 `PASS/PARTIAL/FAIL`。仅能解析 XML、只检查旧截图，或存在未确认的控制流，都不能当成完整自检通过。这个步骤由 AI 执行，不是 Python CLI 自动调用视觉模型。

### 请求 DD/UT

```
对这个函数生成 DD 和 UT
```

代理会：
1. 先运行 `code2flowchart.py source.c --function target_func --dd --ut --project-prefix SWDD_MODULE`；不需要 PNG 时不用 `--all`
2. **跨文件搜索调用者**：`rg -n -F "函数名" -g '*.c' -g '*.h' -g '*.cpp' -g '*.hpp' <项目根目录>`
3. 生成 `.dd.md`（含完整调用关系）
4. 生成 `.ut.md` + `.ut.cpp` + `.ut.c`
5. LLM 补充 Description / Constraint / Verification / Test Goal / PrePost 条件

### 请求 AI 审查

```
审查这个流程图对不对
```

代理会：
1. 运行 `validate.py` 获取结构问题
2. 读取源码对照流程图
3. 写出 `.ai-review.md`（PASS / WARNING / FAIL）

### 请求单元测试或时序集成测试

先读取[筛选后的 UVP/ITP 检查规则](references/code-test-checklists.md)。只保留代码、图、用例与执行证据的关联，不引入安全扫描、资源盘点或客户发布流程。

单元测试示例：

```text
基于当前 C 函数和流程图设计单元测试。核对可行分支、等价类、边界值和故障注入；写明真实 mock 签名、输入、初始状态及断言。未执行就写 NE，不把路径数当成覆盖率。
```

现有 `--ut` 会生成 `.ut.md/.ut.cpp/.ut.c` 草稿。没有真实依赖声明时不再套用 I2C 类型或统一成功返回值；骨架默认使用框架的跳过/忽略保护，补齐实际调用和断言后才移除。零退出码不能证明跳过的用例已通过，覆盖率需单独读取实测报告。

时序或集成测试示例：

```text
检查 PortTask、功率管理函数和驱动调用的真实协作代码，设计接口与超时集成测试。列明真实组件和边界外 mock，给出事件顺序、观测点、时钟和时限来源；阈值不明写 TBD，不操作硬件。
```

AI 按[时序集成测试模式](references/integration-test-design.md)撰写所需的 `.it.md` 或 `.timing.md`；追溯矩阵仅按需生成。不存在 `--it/--timing` 参数，不自动产出已经执行的报告。用户要求执行且环境具备时，再运行项目已有框架并记录实际日志；UT 隔离测试不能冒充真实组件集成，主机逻辑超时测试不能冒充实机时序。

## DD 文档格式 / DD Document Format

```markdown
# Detailed Design: charge_i2c_send

| Field | Value |
|-------|-------|
| Function ID | SWDD_CHARGE_F001 |
| Declaration | static LPI2C_Status_t charge_i2c_send(U8, U8, U16) |
| Description | I2C send with retry mechanism... |
| Constraint | chip_addr must be valid 7-bit I2C address... |
| Verification | status reflects final I2C transaction result... |

## Parameter / Returned Value
| Name | I/O | Type | Range | Default | Description |
|------|-----|------|-------|---------|-------------|
| chip_addr | IN | U8 | 0x00-0x7F | N/A | I2C chip address... |

## Called By
- `charge_apply_single_port_power()` in charge_mana.c:1042
- `charge_enter_shutdown()` in charge_mana.c:1266

## Callings
- `lpi2c_send()`
- `osDelay()`

## Function Evaluation
| Metric | Value |
|--------|-------|
| Branch Num | 3 |
| Cyclomatic Complexity | 6 (Medium) |
| Interactivity | 2 |
| Criticality | 5 |
```

## 用例头与规格表

正式单函数编号用 `--function-id SWDD_MCU_Engineering_F002 --soc MCU`，两轮生成都传相同参数。
`Function ID` 来自 DD，`Test Case No` 为平台、函数编号及三位用例序号。缺正式编号时保留 LOCAL。
用例头的 `Sequence` 是完整边序列（例如 `1_2_3_4_5_12`），不等于路径 ID 或用例编号。
字段、方法枚举、审核要求见[单元测试设计](references/unit-test-design.md#用例头与追溯)。

从仓库根目录运行以下示例；两个文件描述同一条 UT003，导出一行，两个框架均未执行：

```powershell
python code2flowchart/scripts/ut_spec.py code2flowchart/examples/eng_aging_start.ut.cpp.in code2flowchart/examples/eng_aging_start.tst -o UT-spec.xlsx
```

实际项目在编译前准备输入清单，再运行明确指定的可信主机测试并导出。参见[构建证据与导出](references/ut-evidence-and-fixtures.md#构建证据与导出)。

```powershell
python code2flowchart/scripts/ut_spec.py output/clamp_value/clamp_value.ut.cpp output/clamp_value/clamp_value.tst --junit results.xml --manifest test-manifest.json -o UT-spec.csv
```

可只给一种框架。旧 XML 不带清单时不再认证 PASS。新增实际结果、失败原因、运行批次、版本、路径匹配、调用次数及 Requirement Trace 工作表。不带 `--junit` 只提取设计，结果为 NE。`.csv`（UTF-8 BOM）和 `.json` 只需 Python 3.10+。
`.xlsx` 需可调用的 Node.js 和项目或 Codex 桌面环境中的 `@oai/artifact-tool`，按 Function ID 分表并回读校验。
也可把 JSON 交给 `node code2flowchart/scripts/ut_spec_xlsx.mjs UT-spec.json UT-spec.xlsx previews` 输出预览。

## 完整产物清单 / Complete Artifact List

| 文件 | 用途 | 触发方式 |
|------|------|----------|
| `<fn>.drawio` | 可编辑流程图 | 默认 |
| `<fn>.png` | 位图预览，缺 Pillow 时改用 SVG | `--preview` / `--all` |
| `<fn>.svg` | 矢量预览 | `--svg` / `--all` |
| `<fn>.mmd` | Mermaid 文本 | `--mermaid` / `--all` |
| `<fn>.puml` | PlantUML 流程图（DOT 模式） | `--plantuml` / `--all` |
| `<fn>.paths.md` | 分支路径序列 | `--paths` / `--all` |
| `<fn>.report.md` | 转换报告 | `--report` / `--all` |
| `<fn>.analysis.json` | 结构化分析数据 | `--analysis` / `--all` |
| `<fn>.dd.md` | DD 详细设计文档 | `--dd` |
| `<fn>.ut.md` | UT 测试用例设计 | `--ut` |
| `<fn>.ut.cpp` | GoogleTest 跳过态草稿，FFF/gMock 按真实声明配置 | `--ut` |
| `<fn>.ut.c` | Unity 忽略态草稿，CMock 按真实声明配置 | `--ut` |
| `<fn>.ut.template.json` | 用例审查模板 | `--vcast-unit` 且未指定 `--ut-cases` |
| `<fn>.tst` | VectorCAST 单元脚本，未审核记录仅注释 | `--vcast-unit` |
| `<fn>.layout.json` | 候选渲染检查和布局选择记录 | `--auto-layout` |
| `<fn>.ai-review.md` | AI 审查报告 | 代理模式手动触发 |
| `<fn>.self-check.md` | 源码、严格结构与可用视觉自检结果 | 生成或修改后由 AI 执行，不是 CLI 自动生成 |
| `<scope>.it.md` / `.timing.md` | 接口或时序集成测试设计 | AI 按需撰写，不是 CLI 参数 |
| `<scope>.test-traceability.md` | 代码、图版本、UT/IT 与证据映射 | AI 按需撰写 |
| `<scope>.test-result.md` | 真实运行结果、实测值和日志 | 实际执行后记录，未执行不能报 PASS |

## 校验 / Validation

[固定验收样例](examples/acceptance/README.md)用于验证控制流与布局。三段式 `for` 现在显式绘制初始化、条件和更新，图中节点及边号可能变化；更新已有图后，要同步重新生成依赖边号的路径、分析和测试文档。`--detail-level` 保留兼容，但各模式均保留可见控制流，不再自动套用固定功率业务子流程。

```bash
# 结构校验
python code2flowchart/scripts/validate.py code2flowchart/output/<fn>/<fn>.drawio

# 严格模式（CI 门控）
python code2flowchart/scripts/validate.py code2flowchart/output/<fn>/<fn>.drawio --strict

# 可读性评分（越低越好）
python code2flowchart/scripts/validate.py code2flowchart/output/<fn>/<fn>.drawio --score
```

## 浏览器回退 / Browser Fallback

```bash
# 只读查看
python code2flowchart/scripts/encode_drawio_url.py code2flowchart/output/<fn>/<fn>.drawio

# 在线编辑
python code2flowchart/scripts/encode_drawio_url.py --edit code2flowchart/output/<fn>/<fn>.drawio
```

## 入口点路由 / Entry-Point Routing

| 你说 | 代理做什么 |
|------|-----------|
| "画流程图" | **Generate** — 完整 10 步流程 |
| "审查这个图" | **Review** — `validate.py` + AI 审查 |
| "改一下这个标签" | **Refine** — 最小化 XML 编辑 |
| "检查这个图" | **Validate** — 仅运行 `validate.py` |
| "生成单元测试" | **UT** — 审查候选路径，生成待补齐的设计与跳过态骨架 |
| "做时序/集成测试" | **IT/Timing** — 确认真实协作与判据，按需设计或复核执行证据 |

## 硬性限制 / Hard Limits

| 环节 | 最大轮次 | 超限后 |
|------|----------|--------|
| 结构校验重试 | 3 | 展示最后的错误 |
| 视觉自查 | 2 | 展示最后的图片 |
| 用户审查 | 5 | 建议 draw.io 桌面微调 |
| 解析降级 | 3 步 | 标记为 partial |

## 跨文件搜索调用者 / Cross-File Caller Search

代理在生成 DD 时必须搜索项目根目录下的所有 `*.c` `*.h` 文件：

```bash
rg -n -F "charge_i2c_send" -g '*.c' -g '*.h' -g '*.cpp' -g '*.hpp' d:/project/
```

过滤掉函数定义和注释，提取调用者函数名 → 写入 DD 的 Called By 章节。

## 技能路由 / Skill Routing

| 需求 | 用哪个技能 |
|------|-----------|
| C/C++ 控制流流程图 | **code2flowchart** |
| 通用架构/网络/云图 | drawio-skill |
| Markdown 文本图表 | mermaid-skill |
| 严格 UML 图 | plantuml-skill |
| 手绘/白板风格 | excalidraw-skill |
