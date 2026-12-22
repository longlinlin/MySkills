# 主机单测、行为断言与证据绑定

## 先确定验证边界

画图不运行源程序。以下运行步骤仅用于用户要求执行且确认可信的主机单测，不启动目标固件。模板不具备编译或通过的含义。不要让模型决定实际结果，或拿函数当前的返回值当作正确性判据。

1. 根据 DD、接口契约和失败处理规则确定输入、桩调用与预期。未知契约保留为草稿。需求号来自项目，不能编造。
2. 用 `--loop-unroll N` 显式设置每条路径中每个循环的回边预算（默认 1，可选 0 至 32）。多段循环独立计数，嵌套循环按整条路径累计，不是每次重新进入时复位。首轮 do 不是回边。路径预算仍为每函数 200，检查截断及条件编译；预算变化后核对路径而不是复用 P 序号。
3. 同一路径可以有多条不同测试。区分返回码、禁止调用、输出内容、未使用字节与保护区。先验证边号一致，再单独核对行为；匹配路径但返回错误时必须保留 FAIL。
4. 本地模型只建议输入或找遗漏。检查参数域、循环可行性、超时与异常优先级，人工或独立约束确认后才可设置 reviewed。不要执行模型生成的命令或代码。

## 字节缓冲区和顺序桩

整数按值接口可继续用 `--ut-cases`。需要字节指针和有序调用时使用独立生成器，避免覆盖旧草稿。以下命令在仓库根目录执行：

```powershell
python code2flowchart/scripts/code2flowchart.py sensor.c --function sample --function-id DEMO_F003 --soc MCU --analysis --paths --loop-unroll 3 --validate -o graph
python code2flowchart/scripts/ut_fixture.py graph/sample/sample.analysis.json test-scenarios.json -o tests
```

示例函数为 `int sample(uint8_t *dst, uint8_t n) { now(); return read_bytes(dst, n); }`。用真实分析文件内的 source_sha256 和完整 edge_sequence 替换示意值。头文件必须声明被测函数和依赖。以下配置写入 test-scenarios.json：

```json
{
  "source_sha256": "REPLACE_WITH_CURRENT_SOURCE_SHA256",
  "header": "sensor.h",
  "unit": "sample_fixture",
  "clock": "now",
  "mocks": {
    "read_bytes": {"params": ["uint8_t*", "uint8_t"], "return": "int", "unexpected": 1}
  },
  "cases": [{
    "number": 1, "reviewed": true, "edges": [1, 2, 3],
    "inputs": {"dst": {"initial": [0, 0], "expected": [77, 0], "length_param": "n"}, "n": 1},
    "expected": 0,
    "events": [
      {"tick": 123},
      {"call": "read_bytes", "args": [{"buffer": "dst", "out": [77]}, 1], "return": 0}
    ],
    "metadata": {
      "Requirement ID": "DEMO-REQ-10",
      "Test Goal": "Check a single byte transfer",
      "Case Design Method": "Equivalence Classes + Boundary Values",
      "Test Method": "Requirements-based test",
      "Pre condition": "Bus ready; two zero bytes",
      "Post condition": "First byte is 77; second remains zero"
    }
  }]
}
```

- 生成 `sample_fixture.c`、`sample.ut.cpp` 和 `sample.tst`。每个测试目标只链接一份生成夹具。用 C11 编译夹具与被测单元，以 C++14 或更新标准链接 GoogleTest。不要重复链接已替代的依赖。若使用 VectorCAST，导入同一夹具单元的 run_case 及标量 scenario 参数，用真实环境导入并执行 .tst 后才能报告原生结果。
- run_case 返回错误位：1 返回值、2 调用顺序或次数、4 参数、8 缓冲区或保护字节、16 实测路径、32 场景不存在、64 结构体字段、128 全局状态。用例号不按路径去重。未列出的调用会置错；意外返回码可设置 unexpected。时钟是无参 uint32_t 函数。
- 支持有符号或无符号 8/16/32 位整数、32 位 int、uint8_t* 和 const uint8_t*。输入缓冲区 1 至 4096 字节；初始、预期数组等长。建议用 length_param 绑定长度参数。空指针用 null，只有真实接口允许时才使用。桩指针参数指定 buffer 断言指针身份，或 capacity 声明被测函数内部存储的已确认容量；in 校验内容、out 注入值。容量声明必须来自源码，保护字节不是内存安全证明。多级指针、浮点、位域、联合体、数组成员和异步写仍需专用适配。
- 分析出的调用必须逐个归类到 mocks、clock 或 real_calls 数组。仅可链接确认无硬件副作用的真实调用。签名以头文件为准，生成器不解析硬件 ABI。生成夹具使用进程内单实例状态，不适合并发测试。
- 加 `"trace":{"reset":"trace_reset","read":"trace_read"}` 时，由项目提供重置、当前实际路径读取函数（返回短横线连接的边号字符串）和插桩实现。不提供则只能声称行为断言结果，Path Result 为 NE。
- 超时扩充：用例内可加 `"timeout":{"start":4294967280,"limit":60,"operator":">","within":{...},"expired":{...}}`。两套对象分别提供已复核的 edges、events、expected、inputs 和 metadata，替换基础用例的相应字段。在 tick 处使用字符串 `$start` 和 `$now`，生成 59、60、61 ms 三个用例，使用连续三个 number 并按 uint32_t 回绕。支持 > 和 >=；多个截止点分别建模，不能凭时间反推期望结果。

## 结构体与隔离

对 `int sample(Frame *item) { counter = fetch(item); return counter; }`，先提取只含目标函数的 UTF-8 源码，核对项目版本、宏配置和字节哈希，按此文件重新生成分析和路径。头文件提供真实类型，静态桩签名与原定义逐项核对。不要链接原翻译单元，也不要定义宏去掉所有 static。以下是场景配置的顶层增量：

```json
{
  "isolate": true,
  "header": "frame.h",
  "unit": "frame_fixture",
  "structs": {"Frame": {"cache.value": "uint8_t"}},
  "globals": {"counter": {"type": "int", "storage": "static", "reset": 11}},
  "mocks": {"fetch": {"static": true, "params": ["Frame*"], "return": "int", "unexpected": 9}}
}
```

下面是单条 case 的对应增量。保留已复核的 number、edges、metadata 和 reviewed；顶层仍须有 source_sha256。仅填写案例关注且已审核的字段，未列字段按 C 初始化规则置零，不能声称已验证其保持不变。

```json
{
  "inputs": {"item": {"initial": {"cache.value": 3}, "expected": {"cache.value": 7}}},
  "globals": {"counter": {"initial": 5, "expected": 6}},
  "events": [{"call": "fetch", "args": [{"object": "item", "in": {"cache.value": 3}, "out": {"cache.value": 7}}], "return": 6}],
  "expected": 6
}
```

- 结构体按字段路径做指定初始化和比较；不比较填充字节。initial 和 expected 须列全声明字段。事件 object 指向本次非空输入；in 检查读值，out 写回，禁止修改只读对象。使用 C11 编译，字段类型不符应当失败。
- 字节别名可加 `"byte_aliases":["Byte"]`，仅支持与 uint8_t 兼容的类型。枚举可加 `"enums":{"Status":{"OK":0,"ERR":4}}`，由实际头文件校验常量；场景、桩和 unexpected 都要填已列出的整数。
- isolate 模式输出同名的 `.subject.inc`，保留原始字节，编译时只包含一次，证据清单须覆盖原始文件、快照、配置和实际头文件。不支持内嵌预处理指令或其它文件级声明。静态桩和文件级静态整数由配置重建，不代表真实硬件或函数内部 static 局部变量。
- 共享整数可用 `"storage":"extern"`，由主机项目提供定义。每个场景先保存原值、设置初值，正常返回后验证并恢复，即使断言不符也恢复。崩溃、长跳转、并发和异步副作用不由此机制处理。

## 定点变异

只对用户授权运行且可信的自包含主机代码启用。需要本地 GCC，禁止直接执行模型返回的脚本或替换片段。从分析时的目录运行，include 指向真实主机头文件目录。不支持 real_calls、外部状态、独立插桩回调；变异不会运行 GTest 或 VectorCAST 引擎。

```powershell
python code2flowchart/scripts/ut_mutation.py graph/sample/sample.analysis.json test-scenarios.json plan.json --include include --run-host -o mutation-report.json
```

计划行号从快照首行的 1 开始。假设第 3 行是 `return counter;`，以下变异将返回表达式置零。另支持 flip 翻转比较符、shift_boundary 切换是否包含边界、pre_decrement 将指定变量的后置自减改为前置。目标须唯一，不能替换注释或字符串。每个变异都从原始快照独立生成。

```json
{
  "source_sha256": "REPLACE_WITH_CURRENT_SOURCE_SHA256",
  "mutations": [{"id": "zero_return", "line": 3, "kind": "zero", "target": "counter"}]
}
```

工具在临时目录重建同一 C 夹具并执行全部 run_case。基线非零即拒绝评分。KILLED 表示至少一条行为断言捕获差异，failure_masks 按用例号列出错误位。SURVIVED 需检查是否等价、输入是否触发以及是否缺少断言；编译失败、超时、崩溃或输出不完整单列 unresolved。全部检出退出 0，存在存活或未完成退出 1，参数或基线无效退出 2。不要把检出率当作业务正确性或路径覆盖率。

## 构建证据与导出

在干净的构建目录运行，使用同一工作目录编译及执行，尽量使用绝对源文件路径。每次运行使用新的快照、XML 和清单文件名。例如：

```powershell
python code2flowchart/scripts/ut_evidence.py prepare sensor.c sensor.h test-scenarios.json graph/sample/sample.analysis.json graph/sample/sample.drawio tests/sample_fixture.c tests/sample.ut.cpp tests/sample.tst --revision REVIEWED_REV --flags "GCC C11 C++14 HOST_TEST" --snapshot build-inputs.json
# 此处按项目真实配置全量编译并链接 host-tests.exe
python code2flowchart/scripts/ut_evidence.py run --snapshot build-inputs.json --exe ./host-tests.exe --xml results.xml --manifest test-manifest.json
python code2flowchart/scripts/ut_spec.py tests/sample.ut.cpp tests/sample.tst --junit results.xml --manifest test-manifest.json -o UT-spec.xlsx
```

- 输入清单由构建方负责列全，包含实际 UT 源文件、固件快照、配置、桩、头文件、路径记录及脚本。填写真实版本和编译参数。运行器复查构建输入、程序时间、程序哈希、退出码和新 XML；GTest 失败退出码 1 仍写证据，CI 应先归档再报告失败。程序和输入要保留到导出结束。
- 导出重新核对文件内容、报告、程序、用例集合、夹具、文件和行号。仅支持可定位的普通 GTest 声明及独立测试目标。参数化实例、自定义名字和不含位置的第三方 JUnit 不能自动认证。清单用于防止误配，不是防篡改签名或编译过程证明。
- 无清单的 XML 只供排错：未核实的成功为 NE；明确失败、跳过仍记录诊断，Evidence Status 为 UNVERIFIED。无效清单、重复用例和过期证据直接报错。被错误关联的跳过草稿为 INVALID。无 XML 时两平台均为 NE。仅 BOUND 且有有效运行状态、无断言失败和已声明的必需轨迹无误时才判 PASS。
- Excel 按函数分表。Actual Result / Actual Calls 取自测试运行时属性，不按预期填充。Failure Reason 保留断言证据。Requirement Trace 将用分号分隔的需求号拆为多行，缺失标 UNMAPPED；不把一条关联当成一个独立用例。原生 VectorCAST 结果仍需独立归档。
