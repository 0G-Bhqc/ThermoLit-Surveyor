# 评测(evaluation)

金标评测集是本项目可靠性的度量基础:**任何抽取/审计改动,都必须能回答"金标 F1 变好还是变坏"**。

## 金标集格式(`golden/*.jsonl`)

每行一条 JSON:

```json
{
  "id": "bi2te3-nw-001",
  "profile": "thermoelectric",
  "excerpt": "论文原文段落(通常为摘要或输运性质章节)",
  "source": {"title": "示例条目(合成数据,仅演示格式)", "doi": "10.0000/example", "synthetic": true},
  "expected": {
    "material_system": "Bi2Te3",
    "values": {
      "seebeck_coefficient": {"text": "-180 uV/K", "si": -1.8e-4},
      "electrical_conductivity": {"text": "1200 S/cm", "si": 120000.0},
      "thermal_conductivity": {"text": "1.3 W/mK", "si": 1.3},
      "zT_value": {"text": "0.9 @ 350 K", "si": 0.9}
    }
  }
}
```

要点:
- `expected.values.*.si` 为 **SI 单位下的真值**,由人工从原文核对;
- 目前纳入数值评测的仅限**审计引擎已支持 SI 解析的四个字段**:
  `seebeck_coefficient` / `electrical_conductivity` / `thermal_conductivity` / `zT_value`;
  `carrier_concentration`、`mobility` 虽会抽取但尚未做数值审计(M1 扩展解析器后纳入);
- `expected.values` 中未出现的字段默认表示“原文确实没有”，用于考核不编造；如该字段是否存在尚未核验，必须列入 `expected.unassessed_fields`，它不会进入编造率分子或分母。列表不得含未知、重复或已提供真值的字段。
- 目前 `golden/thermoelectric_sample.jsonl` 为**格式演示用的合成样例**,真实金标集
  (20~50 篇热电文献)是 ROADMAP M1 的首要任务——从真实论文原文构建,禁止合成。

## 运行评测

```bash
# 历史 PbTe 文件的一条摘录已退回待审，正式校验目前会拒绝
python eval/evaluate.py --gold eval/golden/thermoelectric_pbte_verified.jsonl --validate

# 合成示例与 3 条待审草稿只用于演示
python eval/evaluate.py --gold eval/golden/thermoelectric_sample.jsonl --mode demo --validate
python eval/evaluate.py --gold eval/golden/thermoelectric_pbte_pending.jsonl --mode demo --validate

# 只有数据全部核验并冻结后，才能对正式金标调用模型进行评测。
```

## 真实模型端到端烟雾测试(real_model_smoke.py)

无需 Sciverse token(检索端用固定语料替身),验证 提示词→LLM→JSON 解析→物理审计→
假说归一→实验方案→报告 全链路:

```bash
# 回放模式(离线可跑):eval/replay_fixtures/ 是一份"金标准示例",
# 展示每个 LLM 环节应当输出什么质量的内容
python eval/real_model_smoke.py

# 真实 LLM 模式:.env 配好任意 OpenAI 兼容端点后(DEEPSEEK_BASE_URL/MODEL/API_KEY)
python eval/real_model_smoke.py --live
```

产物写入 `eval/results/real_model_smoke/`:完整状态 JSON(记录+审计+假说+方案+指标)、
`report.md`、`audit_table.md`。闭环最后一环用 `thermolit --verify` 完成:把"实验测量值"
(SI)对着 smoke 输出的 hypotheses 回验,得到 supported / refuted / inconclusive 与缺口回流。

## 指标

| 指标 | 含义 | 目标 |
|------|------|------|
| 字段召回率 | 真值字段中被正确抽取出 SI 值的比例 | ≥ 0.90 |
| 数值相对误差中位数 | 抽取值 vs 真值(SI 单位)的中位相对误差 | ≤ 5% |
| 编造率 | 原文没有却抽取出值的字段比例 | = 0 |
| 审计一致率 | 对真值记录,物理引擎 flags 的误报率 | ≤ 10% |

指标随每次运行写入 `eval/results/<date>_<gold>.json`,供 CI 与 ROADMAP 进度追踪。

## 开发集与确认集的论文分组

当 `--gold` 用作确认集时，额外指定已审核开发集：

```bash
python eval/evaluate.py --gold CONFIRM.jsonl --development-gold DEVELOPMENT.jsonl --validate
```

该检查在调用模型之前拒绝空集合、缺失或格式无效的 DOI、重复记录编号、两个集合间重复编号及规范化后重复 DOI。它不核验 DOI 是否真实，也无法识别不同 DOI 指向同一研究；同论文或同研究的人工去重仍须在冻结前完成。未传 `--development-gold` 的既有单集运行不会做分组检查，不能据此声称独立确认。候选台账尚未审核，不能当作正式金标。

### 历史摘录复核

`draft-002-10.2320/jinstmet1952` 的原摘录包含互相冲突的样品、组分和温度单位，已保留原文并改为待人工审核；因此整个历史文件的 formal 校验会拒绝。与 [期刊论文原文](https://www.jstage.jst.go.jp/article/jinstmet1952/66/10/66_10_1063/_pdf)的差异及处理记录见 [复核说明](candidates/legacy-gold-recheck-20261110.md)。其他历史条目本轮未逐条复核，不能据此推断均已可靠。

当前模型评测接口没有将目标样品、温度和方向传给抽取器，也不能验证返回值与这些条件的绑定。含多个候选条件的摘录必须先人工处理并验证条件唯一；当记录显式包含 `target_conditions`（顶层或 `expected` 内）时，评测器会在调用模型前拒绝，而不是忽略条件后打分。此检查无法自动发现所有未标注的多条件摘录，也不能把 `unassessed_fields` 当成条件绑定功能。

模型抽取的真值字段须有通过原文包含校验的证据句，且证据句含抽取出的原始数值及单位，才计入召回。缺失或不匹配记录为 `unverified_evidence`，仍计入真值字段分母。此检查采用空白归一后的逐字匹配，可能拒绝原文的等价排版或单位写法，也不能证明样品、温度和方向之间的语义关联。自定义测试抽取器需显式返回 `evidence_required: true` 才启用此检查。

每条评测结果另保留来源 DOI、摘录 SHA-256，以及真值字段的抽取文本、SI 值、证据句和证据检查结果。证据句的存在和数值匹配可供复查，样品条件仍须另行核验。

## 多条件开发评测

`python -m eval.condition_evaluate --gold DEVELOPMENT.jsonl --validate` 校验开发格式，去掉 `--validate` 后调用配置的模型。每条记录提供 `id`、`excerpt`、`target_conditions` 和 `expected.values`。条件可包含 `sample`、`temperature_K`、`direction`、`thermal_type`。每个数值真值包含原文 `text`、SI 值 `si` 和经复核、在摘录中仅出现一次的 `evidence` 片段。

模型只能看到摘录和目标条件。结果须返回对应条件、原文数值及证据句，数值须同时出现在人工标注的证据片段和模型引用中，才能进入数值比较。条件不符、片段不符、符号丢失和不可解析值均不会计作召回。抽取失败保留在字段分母中。目标条件、证据片段与材料语义仍需人工审阅，逐字校验不能自行发现同一句内的语义错配。开发评测报告已标注字段的召回。经审核确认为目标条件下不存在的字段可列入 expected.assessed_absent_fields，用于计算编造率。其余未标注字段不计入分母，抽取失败不会计作零编造。

此接口只用于开发。现有正式金标入口仍拒绝带显式目标条件的记录，已审核的独立数据集和正式评测协议完成后才能推进正式评测。
