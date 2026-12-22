# 单元测试与可选函数说明

Automated Detailed Design and Unit Test generation from C/C++ function analysis. Consumes `analysis.json` produced by `code2flowchart.py` and produces DD/UT artifacts.

## 中文说明

本文是 `code2flowchart` 主技能的 UT 模式说明，不是独立技能。基于函数分析结果生成测试设计文档和待补齐的 GoogleTest/Unity 骨架，函数详细设计文档（DD）仍为按需输出。

生成 UT 前读取 [代码与测试检查规则](code-test-checklists.md)，落实其中的单元测试和证据要求。先确认需求/源码、候选路径可行性、真实类型与隔离边界，再补齐输入、边界、故障注入、mock 返回序列、断言和状态复位。DD 不必先生成；用户只要求测试时不附加无关文档。

时序与真实组件集成按[集成测试模式](integration-test-design.md)处理，不能将全部 mock 的 UT 直接改名为集成测试。

## When to Use

Use this mode when UT is requested and source/analysis are available. Request `--ut` or use an existing `.analysis.json`; `--all`, DD and PNG are not prerequisites.

**Use for:**
- Generating optional function-level DD descriptions grounded in selected source
- Designing UT cases from reviewed graph paths, parameter classes and boundaries
- Generating draft GoogleTest or Unity skeletons; compilation and execution require real project integration
- When the user asks for "详细设计", "单元测试", "DD", "UT", "test case design"

**Do NOT use for:**
- Functions that fail to parse (fix code2flowchart issues first)
- Architecture/system-level design (this is function-level only)

## Workflow

### Mode 1: UT Without Unrelated Outputs

```bash
python code2flowchart/scripts/code2flowchart.py source.c \
    --function target_func \
    --analysis --ut --validate \
    --project-prefix SWDD_CHARGE
```

This parses source, generates the flowchart and analysis, validates structure, and writes UT drafts. Run the main skill's strict and post-generation checks for the diagram. Add `--dd` only when requested; `--all` additionally requires Pillow and creates every artifact.

### Mode 2: Standalone (from existing analysis.json)

```bash
# Generate DD only
python code2flowchart/scripts/dd_generator.py code2flowchart/output/func/func.analysis.json --project-prefix SWDD_CHARGE

# Generate UT only
python code2flowchart/scripts/ut_generator.py code2flowchart/output/func/func.analysis.json --project-prefix SWDD_CHARGE
```

## Output Artifacts

| File | Content |
|------|---------|
| `<fn>.dd.md` | Detailed Design document: Function ID, declaration, description, constraint, verification, parameter table, called-by/callings, function evaluation (branch num, cyclomatic complexity, interactivity, criticality), remark, flowchart link |
| `<fn>.ut.md` | Unit Test design: Test case overview table, detailed test cases per path (ID, sequence, design method, test method, environment, goal, pre/post conditions) |
| `<fn>.ut.cpp` | GoogleTest draft: `TEST_F()` with explicit `GTEST_SKIP`; reviewed scalar cases may use real return and trace assertions |
| `<fn>.tst` | VectorCAST script: reviewed cases only, draft paths remain comments. See [路径单测](../USAGE.md#路径单测). |
| `<fn>.ut.c` | Unity draft: `test_*()` with explicit `TEST_IGNORE_MESSAGE`; configure CMock from real declarations |

## DD Document Specification

### Function ID Convention

```
SWDD_<COMPONENT>_F<SEQ>
```

- `SWDD` — Software Detailed Design prefix (fixed)
- `<COMPONENT>` — Component/module name (configurable via `--project-prefix`)
- `F<SEQ>` — Function sequence number (3-digit, auto-incremented)

Example: `SWDD_CHARGE_F001`, `SWDD_CHARGE_F002`

### DD Sections

| Section | Source | Auto/LM |
|---------|--------|---------|
| Function ID | 单函数优先使用 `--function-id` 指定 DD 编号；其次 `--project-prefix` + 顺序号 | Auto |
| Function Declaration | `analysis.json` → `signature` | Auto |
| Description | `analysis.json` → `description_draft` | Needs LLM enrichment |
| Constraint | Placeholder | Needs LLM enrichment |
| Verification Criteria | Placeholder | Needs LLM enrichment |
| Parameter Table | `analysis.json` → `parameters` | Auto |
| Called By | `analysis.json` → `called_by_in_file` + cross-file search | Auto + Agent |
| Callings | `analysis.json` → `calls` | Auto |
| Branch Num | Count of decision nodes | Auto |
| Cyclomatic Complexity | M = N + 1 | Auto |
| Complexity Level | Low (<2), Medium (2-10), High (>10) | Auto |
| Interactivity | Non-deduplicated call count | Auto |
| Criticality | Called-by count | Auto |
| Flowchart | Links to .drawio/.png | Auto |

### Cross-File Caller Search (Called By)

`code2flowchart.py` only detects callers within the single source file. The agent MUST perform a cross-file search to find all callers across the project:

1. **Identify the project root** — ask the user or infer from the source file path (e.g., `d:\project\code\`).
2. **Search for callers** — use `rg` to search `*.c`, `*.h`, `*.cpp`, `*.hpp` files for function name references:
   ```bash
   rg -n -F "charge_i2c_send" -g '*.c' -g '*.h' -g '*.cpp' -g '*.hpp' <project_root>/
   ```
3. **Filter results** — exclude the function's own definition and comments. A match is a caller if it appears in a function call context (e.g., `charge_i2c_send(...)` in another function body).
4. **Update DD** — if callers are found, list them as `- \`caller_func()\` in \`file.c\``. If none found, write `- (none detected in project)`.

### LLM Enrichment Rules

When the agent runs DD generation, it should:

1. **Description:** Read the function body from source. Describe: what it does, when it's called, main processing logic, external dependencies. Replace the `description_draft` with a 2-4 sentence engineering description.
2. **Constraint:** From the function logic, derive constraints: valid parameter ranges, state preconditions, timing requirements, ordering dependencies. Example: "`chip_addr` must be a valid 7-bit I2C address (0x00-0x7F). `send_buf` must contain exactly 3 bytes."
3. **Verification Criteria:** Based on function exits and side effects: "After call, `status` reflects the final I2C transaction result. On success: `LPI2C_STATUS_OK`. On failure after max retries: last error status."
4. **Called By (cross-file):** Perform the cross-file caller search described above. Update the `called_by_in_file` field with project-wide results before generating the DD document. This is critical because `code2flowchart.py` only scans the single input file.

## UT Document Specification

### 用例头与追溯

按项目测试计划 §6.1.6、§5.5、§5.1 执行。测试代码是规格表的来源，不能在 Excel 和源码里各维护一份。生成式用例先在审过的配置或夹具里维护，重新生成后再从**实际参与测试的文件**提取。手写用例直接维护头注释。

1. 设计与路径：先用 DD 对应函数和实际宏配置确认可达路径，记录图版本。每个函数一个 Function ID、一个工作表。使用 `--soc MCU --function-id SWDD_MCU_Engineering_F002` 时，第三条用例为 `MCU_SWDD_MCU_Engineering_F002_UT003`。已含平台前缀时不重复，省略平台保留历史格式。未提供编号时 `LOCAL_F001` 只作草稿，不能伪造正式需求 ID。
2. 用例设计：每一条具体输入与断言有独立编号，同一路径可设计多条用例，不能按路径去重。自动模板仅给每条候选路径一个起点；额外边界、重试深度和异常场景在项目夹具中独立编号。编号不因排序而复用，重画图后复核所有边序列。
3. 实现：单条用例与头一一对应。GTest 用 `/** ... */` 紧贴 `TEST_F`，脚本用 `--` 注释每一行，放在 `TEST.SUBPROGRAM` 之前。未审核脚本只跟 `-- DRAFT`，不产生 `TEST.NEW`。不要用一条参数化测试头代表多个不同规格。参见 [UT003 GTest](../examples/eng_aging_start.ut.cpp.in) 和 [VectorCAST 草稿](../examples/eng_aging_start.tst)。
4. 执行：核对真实夹具的参数、桩输出、调用次数、禁止行为与断言，再编译执行。GTest 输出 XML，VectorCAST 在对应环境执行并归档其原生报告。主机回放不能标记为原生通过。
5. 提取与追溯：按[导出命令](../USAGE.md#用例头与规格表)关联需求、函数、用例、边序列、来源行与结果。出现缺字段、重号、同号规格冲突或 XML 预期路径过期，先修来源再导出。不同 VectorCAST 适配脚本的相同规格合并一行。构建标识、源码版本、覆盖率报告、缺陷与回归记录单独归档，设计用例数不是覆盖率。

### 字段约定

每个字段单独一行，使用 `@字段名: 值`。下表前 12 项必填，最后一项可选。

| 字段 | 填写与核对 |
|---|---|
| Function Name | 被测函数原名，适配器代调时仍写实际被测函数 |
| Test Case No | 必须等于 GTest 宏第二个参数和脚本 TEST.NAME，后缀 UT001 至 UT999 |
| Sequence | 图上实际经过的边号，用下划线连接；保留回边和重复段，禁止排序、去重或自行补号 |
| Case Design Method | 用例从何推导，允许用 ` + ` 组合多种方法 |
| Test Method | 用什么动态手段验证，不填写代码评审或静态分析 |
| Test Environment | 默认计划为 `software-in-the-loop`；执行后按真实环境复核，不能据此声称实板验证 |
| Function ID | DD 函数编号，不加用例后缀 |
| Test Goal | 本用例要证实或排除的具体行为 |
| Pre condition | 初始状态、输入约束、桩的返回序列与故障注入点 |
| Action | 明确被测调用及参数 |
| Expected Result | 可观测的返回值、输出或行为，与断言对应 |
| Post condition | 最终状态、调用次数、禁止调用或不变性；未测副作用必须说明 |
| Requirement ID | 有独立需求编号时记录，不能用 Function ID 代替 |

### 方法选择

- `Analysis of requirements`：有需求或 DD 处理流程时使用。自动给出的分析只是候选，人工确认才有效。
- `Equivalence Classes`：输入或输出分组，各选代表值。
- `Boundary Values`：在上下限和相邻点取值，通常联合等价类使用。
- `Error Guessing`：易错状态、回读失配、异常指针或重试耗尽。不能仅根据 break、return 或单次回边推断业务结果。
- 动态验证允许 `Requirements-based test`、`Fault injection test` 或 `Requirements-based test (fault injection)`。读取旧头时兼容 `Requirements-base test`、`Requirement-based test`。评审与静态分析在各自记录中管理。

UT003 的故障是写成功后回读内容不匹配，并非写接口返回错误。应核对写入值、读回 AGING_OFF、定时器零调用。用例头标明需求分析与错误推测，验证采用基于需求的故障注入。没有原工程夹具和运行报告前只能列为 NE。

### 配置和执行证据

`reviewed.json` 的每条已确认记录可增加如下配置。函数名、两个编号和路径由生成器绑定，不允许通过 metadata 改写。标签只描述测试，不会自动配置桩或创建断言。

```json
{
  "metadata": {
    "Case Design Method": "Equivalence Classes + Boundary Values",
    "Test Method": "Requirements-based test",
    "Test Goal": "Reject the first integer below the valid range."
  }
}
```

提取器处理本技能生成的独立 `TEST`、`TEST_F`、`TEST_P` 声明与 `.tst` 格式，不执行宏展开。GTest XML 以 `case_id` 属性或同名 testcase 关联，原始边记录仍用短横线。实测路径不符记 FAIL，跳过记 SKIP；缺执行证据保持 NE，没有插桩则实测路径留空。VectorCAST 原生结果未对接，保留 NE。不要把草稿提交为已验证用例。 正式 PASS 还需提供构建前输入快照和本次执行清单，详见[主机夹具与证据绑定](ut-evidence-and-fixtures.md)。编号相同的旧 XML 不构成当前测试已通过的证据。

## 骨架补齐规则

- 复用项目实际使用的 GoogleTest/FFF/gMock 或 Unity/CMock，不混用不同框架不存在的宏。
- 未读取依赖函数头文件前，不生成 `FAKE_VALUE_FUNC` 的参数列表，不给所有依赖套 I2C 类型或成功返回值。
- 每个用例明确准备、实际调用与断言，复位全部 mock 和共享状态。调用顺序只验证设计要求的顺序。
- 新骨架默认 `GTEST_SKIP()` 或 `TEST_IGNORE_MESSAGE()`，补齐真实调用、输入和有效断言后才能移除；不得以零退出码将空骨架报为通过。
- 覆盖率来自真实编译运行报告，设计稿保持 DRAFT，未执行保持 NE。代码生成不是编译、测试或 100% 覆盖率的证据。

## Review Checklist

Before accepting DD/UT output:
- [ ] All DD sections are filled (no empty placeholders except Constraint where N/A)
- [ ] Function ID is unique and follows naming convention
- [ ] Parameter table has correct I/O directions and types
- [ ] 候选路径已按可行性处置，额外边界和故障用例也有源码依据
- [ ] Sequence numbers match edge labels in the .drawio diagram
- [ ] Test goals are path-specific (not generic)
- [ ] 不以 `branch_path_count` 或用例数量代替分支覆盖率
- [ ] 骨架未完成时保持跳过，实际执行状态及证据独立记录
- [ ] 只有执行过项目构建和测试命令，才声称代码已编译或测试通过
