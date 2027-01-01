# ThermoLit-Surveyor

**把文献调研变成可审计的假说、实验方案，以及对实测结果的确定性回验。**

ThermoLit-Surveyor 是一个**零第三方依赖核心**（仅 Python 3.11+ 标准库）、缺口驱动、物理约束的文献调研与假说回验框架。首个领域插件覆盖**热电输运**（Seebeck 系数、电导率、热导率与 zT）。文本中的数值被解析为 SI 单位并由代码审计；假说判定由声明的变量与阈值计算，而不是交给语言模型自由生成。

默认检索后端为公开免费的 **OpenAlex**（也可通过 `--provider crossref` 切换至 **Crossref**）；`[sciverse]`、`[export]`、`[server]`、`[ui]` 均为可选插件。

[离线审计与回放](#离线审计与回放) · [真实调研](#真实调研) · [工作流程](#工作流程) · [成熟度](#证据与成熟度) · [边界](#边界与非声明) · [English](README.md)

[![CI](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml/badge.svg)](https://github.com/0G-Bhqc/ThermoLit-Surveyor/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-green.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)

```text
文献 → 结构化抽取 → 确定性物理审计 → 缺口定向检索
 ↑                                                    ↓
 └──── 实测结果回验 ← 可证伪假说 ← 实验方案设计
```

审计层在代码中计算 `κ_e = L·σ·T`、`κ_l = κ_tot − κ_e`、`zT_calc = S²σT/κ` 等关系。假说被表示为包含规范 SI 变量和数值阈值的结构化对象，因此后续测量可以得到 `supported`、`refuted` 或 `inconclusive`。

## 离线审计与回放

核心安装**零第三方运行时依赖**（仅使用标准库 `urllib`、`sqlite3`、`dataclasses`、`json`）。

```bash
git clone https://github.com/0G-Bhqc/ThermoLit-Surveyor.git
cd ThermoLit-Surveyor
python -m pip install --no-deps -e .
python -m unittest discover -s tests -v
```

对任意记录 JSON（数组或 `{"all_records": [...]}`）执行离线零 LLM 物理审计：

```bash
thermolit --audit records.json
```

运行合成回放（**不需要 API key、网络、模型调用或付费服务**）：

```bash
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

## 真实调研

真实模式调用任意 OpenAI 兼容 `/chat/completions` 端点，默认使用公开免费的 **OpenAlex** 检索接口（`--provider openalex` 或 `--provider crossref`），无需检索密钥。

```bash
export DEEPSEEK_API_KEY="your_api_key"            # PowerShell: $env:DEEPSEEK_API_KEY="..."
thermolit --query "PbTe thermoelectric lattice thermal conductivity phonon scattering" \
  --provider openalex \
  --output_report "pbte_survey_report.md"
```

可选插件：

| Extra | 安装命令 | 用途 |
|---|---|---|
| `sciverse` | `pip install -e ".[sciverse]"` | 可选 Sciverse 检索插件（`--provider sciverse` + `SCIVERSE_TOKEN`） |
| `export` | `pip install -e ".[export]"` | 导出 `.docx` 报告（`--export_docx`） |
| `server` | `pip install -e ".[server]"` | 可选 FastAPI 服务（`uvicorn thermolit.api:app`） |
| `ui` | `pip install -e ".[ui]"` | 可选 Gradio 演示界面（`python -m thermolit.ui`） |
| `dev` | `pip install -e ".[dev]"` | `pytest`、`ruff`、`httpx` |

`.env` 由标准库自动加载，配置项见 `.env.example`。断点续跑（`--checkpoint run.db`）直接使用标准库 `sqlite3`，无需额外依赖。

### 回验实测结果

实验完成后，提供 SI 测量值和该次运行产生的假说：

```bash
thermolit --verify measurements.json \
  --hypotheses ../thermolit-smoke-out/smoke_<timestamp>.json \
  --verify-output ../thermolit-smoke-out/verification.json
```

`measurements.json` 格式为 `{"measurements": {"S": ..., "sigma": ..., "kappa": ..., "T_K": ...}}`。默认拒绝覆盖已有输出，只有显式 `--force` 才替换。

## 工作流程

| 阶段 | 确定性职责 |
|---|---|
| 抽取 | 按标准库 dataclass schema 校验结构化记录 |
| 审计 | 解析单位、归一为 SI、计算派生量、标记矛盾 |
| 缺口定位 | 根据缺失或解析失败字段生成补查查询 |
| 假说 | 拒绝变量、阈值或判据不合格的条目 |
| 实验设计 | 检查测量目标与假说引用 |
| 回验 | 用实测 SI 值逐条评估声明判据 |
| 合成 | 让报告叙述以程序生成的审计表为数值基准 |

编排层为纯 Python 顺序流水线（`src/thermolit/graph.py` 中的 `SurveyPipeline`），支持可选 SQLite 阶段断点续跑。领域知识通过 `DomainProfile` 插件接入。

Python 入口：

```python
from thermolit import (
    THERMOELECTRIC_PROFILE,
    OpenAlexProvider,
    audit_records,
    evaluate_hypotheses,
    run_agent,
)

state = run_agent("PbTe thermoelectric zT decoupling", profile=THERMOELECTRIC_PROFILE)
print(state["audit_table_md"])
print(state["hypotheses"])
print(state["experiment_plan"])
```

## 证据与成熟度

| 能力 | 状态 | 范围 |
|---|---|---|
| 零依赖核心 | 离线验证 | 纯标准库运行时（`dependencies = []`） |
| 单位解析与热电物理审计 | 离线验证 | 纯函数与单元测试 |
| 离线 `--audit` 与合成回放 | 离线验证 | 审计表、流水线、假说、方案与报告，无 API 调用 |
| OpenAlex / Crossref 检索器 | 离线单测验证 | 摘要还原、JATS 标签剥离、数值密度排序、缓存 |
| 假说回验 | 离线验证 | 规范 SI 变量与显式判据 |
| 正式金标评测 | **未完成** | sample 为合成数据；一条历史记录待审 |
| 真实检索 / 模型质量 | 取决于环境 | 需要真实网络与模型凭证 |

当前版本为 **0.7.0**，版本历史以 [CHANGELOG.md](CHANGELOG.md) 为准。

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
| [使用说明](docs/usage.md) | 配置、CLI、检索源与 Python 工作流 |
| [适用边界](docs/boundaries.md) | 领域、证据类型与非目标 |
| [评测说明](eval/README.md) | 回放、真实烟雾测试与金标状态 |
| [评测方法](docs/eval.md) | 指标与评估流程 |
| [ROADMAP.md](ROADMAP.md) | 后续计划 |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 开发与 PR 要求 |

## 开源协议

本项目采用 [Apache-2.0](LICENSE)。仓库内的回放夹具与 sample gold 为合成教学数据。
