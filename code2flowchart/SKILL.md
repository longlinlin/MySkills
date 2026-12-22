---
name: code2flowchart
description: Convert C/C++ functions to editable draw.io control-flow diagrams, optionally export Mermaid or PlantUML from the same graph, and review or refine the result against source. 适用于代码转流程图、嵌入式重试与清理路径、分支覆盖分析和已有流程图审查，也支持按需设计单元、接口和时序集成测试。不用于架构图、通用 UML 或其他语言的解析。
---

# code2Flowchart

输入是 C/C++ 函数定义，主要交付物是可编辑的 `.drawio`。需要 Python 3.10+；仅 PNG 预览需要 Pillow。生成源文件不依赖图形软件。不要执行输入程序。优先在本机处理源码和含源码的图，不把文件或编码后的图表链接发送给外部服务。

## 入口

| 任务 | 操作 |
|---|---|
| Generate 生成 | 按下面步骤读取源码、构图、验证。复杂文件优先一次选一个函数。 |
| Review 审查 | 先做结构校验，再按[审查协议](references/ai-flowchart-review.md)对照源码和实际渲染，记录证据、疑点及 PASS / WARNING / FAIL。 |
| Refine 微调 | 保留无关节点、ID 和用户布局，最小化修改 XML。若改变逻辑或编号，复核本次交付的所有格式及报告，不能声称旧文件已同步。 |
| Validate 检查 | 直接运行 `scripts/validate.py`，区分结构错误、几何警告和未验证的源码语义，不自动重生成覆盖原图。 |

生成、微调或审查前阅读[控制流与绘图规范](references/flowchart-conventions.md)。重试、RTOS 任务、外设、公共清理标签另看[嵌入式模式](references/c-control-flow-patterns.md)。示例业务名称不能代替当前函数的真实语义。

## 从源码到控制流

1. 找到完整定义，先读函数体、宏和相关声明。粘贴的代码可临时存为 `.c` 或 `.cpp`。不能凭名字或注释推断行为。若存在同名重载，先隔离目标定义。
2. 分别列出顺序、选择、循环结构，区分正常出口和跳转目标，再布局。保留副作用、状态更新、硬件调用、错误处理和清理；不要把普通嵌套循环猜成某种业务重试。普通调用不递归展开。
3. 三段式 `for` 的初始化只执行一次。正常完成和 `continue` 经过更新，`break` 跳过更新；空更新不补造 `i++`。详见[跳转模板](references/flowchart-conventions.md#for-中的-continuebreak-绘制规则)。`while` 先判断，`do/while` 后判断。没有条件的循环不应有隐式假出口。
4. `switch` 保留贯穿、空标签、`default` 或未匹配路径。仅可继续的出口合流。`break` 退出最近的循环或 switch，`continue` 指向最近的循环；`goto` 到实际标签，`return` 到函数出口。检查 `throw/catch`、终止调用和线程目标是否与源码一致。
5. 轻量解析器不是编译器。条件编译需传 `--define NAME` / `--undef NAME` 或使用预处理源码；未知条件默认报错。仅明确接受部分图时用 `--allow-partial`，报告 **PARTIAL**，核对 `conditional_compilation_lines`，不可据此生成已验证测试结论。优先使用用户提供的当前配置预处理结果；不可把互斥配置当成同时执行。未解析宏、模板、异常和间接调用同样需要人工确认。不要交付已知错误的图并声称成功。

## 运行与产物

以下命令从 skill 所在的父目录运行；其他目录请用脚本绝对路径。指定 `-o` 把结果写入项目输出目录，不污染 skill 安装目录。校验和渲染以 CLI 输出的实际路径为准。

```bash
python code2flowchart/scripts/code2flowchart.py source.c --function target -o output --validate
python code2flowchart/scripts/code2flowchart.py source.c --function target -o output --validate --mermaid --plantuml
```

- 默认仅 `output/target/target.drawio`。按需求选择 `--mermaid`（`.mmd`）、`--plantuml`（`.puml`，DOT 模式）或两者。三者共用一张控制流图，自动布局可以不同。多格式检查方法见[本机渲染](references/flowchart-conventions.md#多格式产物与本机渲染)。
- `--detail-level standard` 展开三段式循环，合并连续初始化和赋值；`overview` 可收紧无跳转的循环头；`detailed` 分开普通语句。各模式均不得替换循环体或删掉退出路径。
- `--svg`、`--preview` 是脚本自身的预览。缺少 Pillow 时保留 SVG 并提示，显式请求 PNG 的 CLI 返回非零。预览不能代替原生 draw.io 渲染。
- 覆盖分析按需加 `--paths --analysis --report`。路径枚举不做数据流分析，每个循环默认展开一次回边，可用 `--loop-unroll 0..32` 调整，每函数默认最多列 200 条；既可能有不可行路径，也可能漏掉多轮循环。不可当作完整覆盖率或可达路径总数。
- 测试先看[代码与测试检查规则](references/code-test-checklists.md)。DD/UT 参见[单元测试设计](references/unit-test-design.md)，接口与时序参见[集成测试设计](references/integration-test-design.md)。骨架属于草稿，不代表实际执行。`--dd`、`--ut` 从本次分析生成，可加 `--project-prefix`。`--all` 含两种文本图、预览、报告、校验及 DD/UT，普通绘图不要默认开启。Dify 集成参见[配置](references/dify-agent-setup.md)。

## 验收

生成或修改后按[自检规则](references/flowchart-self-check.md)运行 `validate.py --strict`，在图旁写 `<basename>.self-check.md`。缺少渲染证据标为 PARTIAL。改变布线前阅读[布局调研](references/layout-research.md)，修改后运行[固定验收样例](examples/acceptance/README.md)。只有复现旧版隐形锚点布局时使用 `--joined`。

默认紧凑直连，按节点边界压缩留白，多路合流保留独立折线。复杂单函数已有本地评分权重时，可按[训练与使用](USAGE.md#本地布局评分)指定 `--layout-model`，复核交叉、穿框、共线及标签。未指定不加载模型，不自动训练或联网。

复杂单函数建议加 `--auto-layout`：逐个渲染候选并检查 XML 和 SVG，读取 `.layout.json` 中的选中项和残留问题。核对 `missing_jump_bridges`、`long_return_edges`、`return_excess_px` 和 `merge_density`；真合流不加桥，长线和拥挤需目视判断。文字边界是估算，仍需查看原生图。

## 从路径到单测

涉及 GTest、GoogleTest、VectorCAST、VCAST 或 .tst 时按[路径用例流程](USAGE.md#路径单测)操作。先核对函数、宏配置、路径是否截断和跳转目标，再以函数名、P 编号、完整边序列关联用例。只有核实当前任务句柄后才用 `--self-task-handle`。不要从 `break`、任务 API 名或单一路径推断业务成功。类型化 catch 只作候选分析，不推断 C++ 类型匹配。

每个 GTest 和 VectorCAST 用例上方都要有[统一的 12 字段用例头](references/unit-test-design.md#用例头与追溯)。核对 DD 编号、用例名与完整边序列，区分设计方法和动态验证方法。需要表格时用 [ut_spec.py](scripts/ut_spec.py) 从实际测试文件提取 CSV、JSON 或按函数分表的 Excel，参见[导出命令](USAGE.md#用例头与规格表)。不能把静态检查、主机回放或未执行示例记为测试通过。

未复核的路径在 GTest 保持跳过，在 .tst 只写注释。提供已确认的输入、预期和头文件后用 `--ut-cases` 绑定。记录生成、编译、执行、观测路径四个不同状态，只有真实插桩与断言才可报告实测路径。VectorCAST 环境不可用时写明未导入或未执行。

涉及字节缓冲区、结构体指针、全局状态、静态桩、虚拟时钟、超时边界或执行结论时，先读[主机夹具与证据绑定](references/ut-evidence-and-fixtures.md)。用 `ut_fixture.py` 从审核过的场景生成 C 桩和两套测试，禁止按当前实现反推行为预期。构建前用 `ut_evidence.py prepare`，显式执行可信的主机测试用 `run`，再用 `ut_spec.py --junit ... --manifest ...`。无清单的 XML 不能给出 PASS；实测路径匹配不代表行为正确。

需验证断言有效性时，对可信的单函数主机快照做[定点变异](references/ut-evidence-and-fixtures.md#定点变异)。先检查未改动的基线；再分别改变条件、实参、字段写回或返回值。区分断言检出、未检出和未完成，不能把编译错误当成检出，也不能把变异结果当成原函数的测试结果。

1. 必须通过 `--validate` 或 `python code2flowchart/scripts/validate.py output/target/target.drawio`。非零退出码先排查；警告逐项核实。`--strict` 可将警告视为失败，`--score` 比较同一张图的不同布局，越低越好。XML 合法不证明语义正确。
2. 对照源代码逐条追踪首轮不进入、正常一轮、跳转、提前返回和清理路径，只检查真实存在的分支。检查 Start、End 和所有箭头方向，不能凭空添加到 End 的路径。未解析到函数时停止，不交付空图。
3. 分支直接连到共同的实际步骤或 End，默认所有格式禁止插入黑色圆点、空心圆或隐形占位节点。主线优先从上方进入，旁路从侧面进入，箭头只落在实际目标边界。边编号连续为 `1..N`，核对路径报告、JSON 和其他格式。
4. 有本机 CLI 时用原生工具渲染并查看全图和细节。检查形状重叠、标签截断、悬空连接、画布越界、穿框、共线堆叠和标签冲突。优先调整尺寸、间距、锚点和正交航点。真合流连接同一节点，独立交叉用跳线桥。零警告不能替代目视检查。
5. 报告实际交付路径、已执行的检查及未验证项。没有渲染工具或视觉能力时，如实说明。需要审查时将结果写到图旁的 `<函数名>.ai-review.md`。反馈微调后重新验证。

结构校验最多重试 3 次，视觉自查最多 2 轮，按用户反馈微调最多 5 轮。解析失败时最多尝试 3 步：隔离函数、核实宏或简化模板、明确标注未解析部分；仍有问题就报告限制与待确认项。
