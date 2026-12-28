# EA-017 · 从源码提出可证伪的时间戳假设

[EA-016](stamp-investigation.md) 的七种行为可以全都与观测冲突。EA-017 允许提出一条新计算式，并用提案方没见过的输入检查它能否预测发布值。这里的开放性限于整数时间戳表达式。没有任意代码执行、补丁写入或车辆控制能力。

## 本地复现

在仓库开发环境运行。首次使用新目录。以下命令不读取模型 Key。

```powershell
python -m scripts.discover_stamps --output runs/discovery
python -m scripts.discover_stamps --output runs/discovery --verify
```

打开 `index.html` 查看公式、源码行、逐条预测和反例。`review.json` 中的 first_counterexamples 给出每种旧假设第一次预测错误的记录，数组和 index 从 0 开始，页面序号从 1 开始。退出码 0 表示报告生成或核验成功，报告中仍可能有反例。核验逐字节比较结果，不能替代对原始证据来源的认证。

## 如何判断

1. 每例可见入口、一个同目录辅助模块和前三组独立重置实验。每组仅公开初始、前一帧、当前采集戳、当前到达戳及末帧发布戳。模型单次生成公式和引用位置，没有备选公式列表。静态对照只看源码。
2. 原七种规则逐条核对。增强静态分析从 `publish(stamp, arrival, prev, first)` 出发，跟随一层显式相对导入，展开参数、局部赋值、别名、直接返回和 divmod 解包。动态分派及复杂控制流可能没有结果。
3. 提案解释器只接受十进制整数、四个输入、加减乘、正整数整除与取余、双参数 min/max、单比较条件表达式。限制文本长度、语法树节点、深度及中间整数范围。不调用 eval、exec 或目标工程。预测值必须在 0 和到达戳之间。
4. 宿主检查文件、非空 return 行及逐条纳秒预测。任一留出反例都会推翻提案。至少要有两种不同于可见样本的新输入。只有所有旧规则均被证据排除、提案又通过全部观测，才标记为新候选。源码位置单独评分。外部工程仅确认所引行存在，未核定该行是否实际运行。
5. 演示用 500 ms 阈值。假设该帧持续是最新帧，帧龄严格大于阈值才算过期。报告列出的闭区间是从到达时刻起，分别使用原始采集戳与观测到的发布戳会产生不同判断的整数纳秒区间。它不代表真实制动时刻。

## 本轮结果

每例共八组人工构造的输入输出，前三组可见，后五组留出。没有实际运行这些合成模块或实车。两种方法都在前三例通过全部观测，并匹配预设的计算行。

| 合成场景 | 复核后的解释 | 工程意义 |
|---|---|---|
| 两帧时间取中点 | 上一帧时间加上两帧差值的一半并向下取整 | 时间戳滞后可能使过期判定提前 |
| 帧龄上限 | 取采集戳和到达前 80 ms 中较晚的一个 | 660 ms 的旧帧在到达时看上去只有 80 ms |
| 秒与纳秒拼接 | 初始帧的整秒部分加上当前帧的秒内余数 | 跨秒时可能平白增加一秒帧龄 |
| 遥测对照 | 仅统计时延，发布值仍等于采集戳 | 已有规则相容，不计为新机制 |
| 源码与后续数据冲突 | 第 5、6 组分别预测 5031、6130 ms，实际给定 5030、5550 ms | 两条提案都被推翻，应核对部署路径、运行条件与配对 |

第二例和第五例给提案方的内容完全相同。仅凭源码和前三组数据无法区分两个案例。它们是配对压力测试。三组新行为都超出旧七种假设，DeepSeek Flash 和跨文件静态推导均定位 3/3，没有观测到模型相对增强静态规则的增益。当前证据只适用于这些受控片段，不能据此声称在未参与设计的第三方工程上有同等表现。

## 接入未登记的本地工程

沿用 [EA-016 配对观测格式](stamp-investigation.md#接入已有本地工程)。准备 5 至 12 组实验，先固定排序。Git 完整提交号和入口 SHA-256 必须匹配。可选辅助文件须与入口同目录。每份 Python 文件最多 64 KiB、1500 行。先确定时间域和配对有效性，外部观测的原始归档由提供者负责核验。

```powershell
$project = @(
    "--observations", "runs/paired.json",
    "--repository", "runs/robot",
    "--helper", "src/sensor/codec.py",
    "--timeout-ns", "500000000"
)
python -m scripts.discover_stamps @project --output runs/local-static
python -m scripts.discover_stamps @project --prepare --output runs/private-brief
```

没有辅助文件时去掉 helper 一行。省略阈值时只分析时间戳。第二条命令按需导出本地 `request.json`，其中包含所选源码全文和前三组样本，须按工程源码的保密要求保存。独立评测应先生成提案，再查看完整报告。可在受信任的本地环境准备如下 JSON 提案，用请求内的 request_sha256 绑定可见输入。

```json
{
  "schema_version": "stamp-proposal/v1",
  "request_sha256": "<填入本地请求的摘要>",
  "proposal": {
    "expression": "max(stamp, arrival - 80000000)",
    "file": "helper",
    "line": 3
  }
}
```

变量 stamp、arrival、prev、first 依次表示末帧采集戳、末帧到达戳、上一帧采集戳及第一帧采集戳。单帧时 prev 等于 first。单位全部为 ns。file 取 entry 或 helper，line 从 1 开始。

```powershell
python -m scripts.discover_stamps @project --proposal runs/proposal.json --output runs/local-review
python -m scripts.discover_stamps @project --proposal runs/proposal.json --output runs/local-review --verify
```

## 固定合成样例的可选云端对照

外部工程入口仅支持本地分析和导入提案。云端入口单独锁定五组样例及可见数据的摘要。预览不联网。已有记录时跳过 live，直接使用 record。新一轮 live 需要明确授权、本机 DEEPSEEK_API_KEY 和所核对的预览摘要，会产生费用。

```powershell
python -m scripts.discover_stamps --preview
python -m scripts.discover_stamps --live "确认的预览摘要" --output runs/flash-once
python -m scripts.discover_stamps --record runs/flash-once --output runs/discovery-model
python -m scripts.discover_stamps --record runs/flash-once --output runs/discovery-model --verify
```

每例最多一次请求，每次预留 4096 输入和 512 输出 token。用量未知、超出预留、服务异常或拒答时停止。保存结构化提案和用量，不保留模型自由文本。live 未完整获得五条合法响应返回 1。record 和 verify 均不联网。本轮共五次请求，按仓库预设费率估算 0.009604 元，实际以服务商账单为准。
