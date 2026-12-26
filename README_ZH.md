# ThermoLit-Surveyor

**把文献调研变成可审计的假说、实验方案，以及对实测结果的确定性回验。**

ThermoLit-Surveyor 是一个缺口驱动的物理科学研究闭环智能体框架。首个领域插件覆盖**热电输运**（Seebeck 系数、电导率、热导率与 zT）。文本中的数值被解析为 SI 单位并由代码审计；假说判定由声明的变量与阈值计算，而不是交给语言模型自由生成。

[离线回放](#离线回放) · [真实调研](#真实调研) · [工作流程](#闭环如何工作) · [成熟度](#证据与成熟度) · [边界](#边界与非声明) · [English](README.md)

[![CI](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml/badge.svg)](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-green.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

```text
文献 → 结构化抽取 → 确定性物理审计 → 缺口定向检索
 ↑                                                    ↓
 └──── 实测结果回验 ← 可证伪假说 ← 实验方案设计
```

审计层在代码中计算 `κ_e = L·σ·T`、`κ_l = κ_tot − κ_e`、`zT_calc = S²σT/κ` 等关系。假说被表示为包含规范 SI 变量和数值阈值的结构化对象，因此后续测量可以得到 `supported`、`refuted` 或 `inconclusive`。

## 离线回放

要求 Python 3.11+ 及项目依赖。回放使用仓库内的合成抽取记录，**不需要 API key、网络、模型调用或付费服务**。

```bash
git clone https://github.com/0G-Bhqc/ThermoLit-Surveyor.git
cd ThermoLit-Surveyor
python -m pip install -e ".[dev]"
python -I -B eval/real_model_smoke.py --out ../thermolit-smoke-out
```

终端会显示 replay 模式与阶段计数，最终输出 `[smoke] PASS`。产物目录包含：

```text
../thermolit-smoke-out/
├── report.md          # 调研报告与实验方案
├── audit_table.md     # 程序计算的物理审计表
└── smoke_<timestamp>.json
```

回放验证的是编排与报告链路，**不代表**真实检索质量或科学结论已经成立。

运行离线测试：

```bash
python -m unittest discover -s tests -v
```

## 真实调研

真实模式需要 Sciverse Token 与 OpenAI 兼容的模型端点，会产生 API 费用；查询规模、模型和检索设置决定运行时间与成本。

```bash
export SCIVERSE_TOKEN="your_sciverse_token"       # PowerShell: $env:SCIVERSE_TOKEN="..."
export DEEPSEEK_API_KEY="your_api_key"            # PowerShell: $env:DEEPSEEK_API_KEY="..."
thermolit --query "PbTe thermoelectric lattice thermal conductivity phonon scattering" \
  --output_report "pbte_survey_report.md"
```

项目自动加载 `.env`，配置项见 `.env.example`。请直接从 [Sciverse](https://sciverse.opendatalab.com) 与模型服务商获取凭证；可通过 `DEEPSEEK_BASE_URL` 和 `DEEPSEEK_MODEL` 切换 OpenAI 兼容端点。

### 回验实测结果

实验完成后，提供 SI 测量值和该次运行产生的假说：

```bash
thermolit --verify measurements.json \
  --hypotheses ../thermolit-smoke-out/smoke_<timestamp>.json \
  --verify-output ../thermolit-smoke-out/verification.json
```

`measurements.json` 格式为 `{"measurements": {"S": ..., "sigma": ..., "kappa": ..., "T_K": ...}}`。命令把 `evaluations`、`next_gap_queries` 和接受的测量值写入 JSON；默认拒绝覆盖已有输出，只有显式 `--force` 才替换。回验结论只对输入的测量与假说定义负责。

## 闭环如何工作

| 阶段 | 确定性职责 |
|---|---|
| 抽取 | 按领域 schema 校验结构化记录 |
| 审计 | 解析单位、归一为 SI、计算派生量、标记矛盾 |
| 缺口定位 | 根据缺失或解析失败字段生成补查查询 |
| 假说 | 拒绝变量、阈值或判据不合格的条目 |
| 实验设计 | 检查测量目标与假说引用 |
| 回验 | 用实测 SI 值逐条评估声明判据 |
| 合成 | 让报告叙述以程序生成的审计表为数值基准 |

领域知识通过 `DomainProfile` 接入，包括抽取 schema、审计引擎、表格渲染、缺口提示与合成指令。LangGraph 编排层与领域无关；新增领域仍需要独立的物理规则、数据与测试。

Python 入口：

```python
from thermolit import run_agent, evaluate_hypotheses, THERMOELECTRIC_PROFILE

state = run_agent("PbTe thermoelectric zT decoupling", profile=THERMOELECTRIC_PROFILE)
print(state["audit_table_md"])
print(state["hypotheses"])
print(state["experiment_plan"])
```

## 证据与成熟度

| 能力 | 状态 | 范围 |
|---|---|---|
| 单位解析与热电物理审计 | 离线验证 | 纯函数与单元测试 |
| 合成端到端回放 | 离线验证 | 图编排、假说、方案与报告，无 API 调用 |
| 假说回验 | 离线验证 | 规范 SI 变量与显式判据 |
| DomainProfile 扩展点 | 已实现 | 含热电 profile；新领域需另行验证 |
| 正式金标评测 | **未完成** | sample 为合成数据；一条历史记录待审 |
| 真实检索 / 模型质量 | 取决于环境 | 需要凭证，不能由离线回放推出 |

当前版本为 **0.6.1**，版本历史以 [CHANGELOG.md](CHANGELOG.md) 为准。历史 Windows 运行记录为 138 通过、1 跳过、1 个 SQLite 临时目录清理错误；这不代表所有环境当前均全绿。

## 边界与非声明

- **研究助手，不是自主科学家。** 不执行实验、不建立因果关系，也不替代领域专家审查。
- **确定性检查不保证输入正确。** 抽取错误、元数据缺失和不完整的领域模型仍可能产生看似自信的报告。
- **回放使用合成数据。** 真实文献覆盖与模型行为需要单独评估。
- **正式评测尚未完成。** 不要把 sample gold 当成已完成基准。
- **凭证与文献集合属于私有数据。** 不要在公开 issue 中发布 API token、受限全文或敏感服务器配置。
- 应用到新领域前，请完整阅读[适用边界与定位](docs/boundaries.md)。

## 文档地图

| 文档 | 用途 |
|---|---|
| [使用说明](docs/usage.md) | 配置、CLI 与 Python 工作流 |
| [适用边界](docs/boundaries.md) | 领域、证据类型与非目标 |
| [评测说明](eval/README.md) | 回放、真实烟雾测试与金标状态 |
| [评测方法](docs/eval.md) | 指标与评估流程 |
| [ROADMAP.md](ROADMAP.md) | 后续计划 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发与 PR 要求 |

可选服务模式：

```bash
python -m pip install '.[server]'
uvicorn thermolit.api:app --port 8000
```

API 提供 `POST /survey` 与 `GET /jobs`；部署、访问控制与数据权限由运营者负责。

## 贡献

有价值的贡献包括：

- 新 `DomainProfile`：schema、审计规则、合成夹具与测试；
- 可复现的单位解析或物理审计边界案例；
- 来源清楚、评审状态明确的评测记录；
- 带离线测试的报告或 CLI 改进。

新功能应附带离线覆盖。修改假说语义、回验规则或图契约前，请先开 Issue。

问题与建议：[GitHub Issues](https://github.com/0G-Bhqc/ThermoLit-Surveyor/issues) · 安全：[SECURITY.md](SECURITY.md) · 行为准则：[CODE_OF_CONDUCT.md](.github/CODE_OF_CONDUCT.md)

## 引用

```bibtex
@software{thermolitsurveyor2026,
  author = {0G-Bhqc},
  title = {ThermoLit-Surveyor: Physics-Constrained Research-Loop Agent Framework},
  year = {2026},
  url = {https://github.com/0G-Bhqc/ThermoLit-Surveyor}
}
```

## 开源协议

本项目采用 [Apache-2.0](LICENSE)。仓库内的回放夹具与 sample gold 为合成教学数据，不再分发第三方论文、图片或受限文献集合。
