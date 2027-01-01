# 使用指南

## 安装

核心包零第三方运行时依赖（Python 3.11+ 标准库）:

```bash
git clone https://github.com/0G-Bhqc/ThermoLit-Surveyor.git
cd ThermoLit-Surveyor
pip install --no-deps -e .
```

可选 extras:`sciverse`（Sciverse 检索插件）、`server`（FastAPI）、`export`（docx）、`ui`（Gradio）、`dev`（pytest/ruff/httpx）。断点续跑直接使用标准库 `sqlite3`,无需额外安装。

## 凭证配置

复制 `.env.example` 为 `.env`（标准库自动加载）:

```ini
THERMOLIT_PROVIDER=openalex   # openalex（默认，免密钥）| crossref | sciverse
SCIVERSE_TOKEN=...            # 仅 --provider sciverse 时需要
DEEPSEEK_API_KEY=...          # 任意 OpenAI 兼容 /chat/completions 端点
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-v4-flash
# 可选
THERMOLIT_CACHE=eval/cache/runs.db   # 启用 SQLite 结果缓存
```

## 命令行

```bash
thermolit --audit records.json                                   # 离线零 LLM 物理审计
thermolit --query "PbTe thermoelectric zT decoupling"            # 默认 OpenAlex 检索
thermolit --query "PbTe thermoelectric" --provider crossref      # 切换 Crossref
thermolit --query "PbTe thermoelectric" --provider sciverse      # 可选 Sciverse 插件
thermolit --export_docx report.docx                              # 同时导出 docx
thermolit --checkpoint run.db                                    # stdlib sqlite3 断点续跑
thermolit --no-doi-check                                         # 关闭 DOI 核验

# 实验结果回验(不执行调研)
thermolit --verify results.json        # {"measurements": {"S": -1.8e-4, "sigma": 1.2e5, ...}}
```

## Python 库

```python
from thermolit import (
    THERMOELECTRIC_PROFILE,
    OpenAlexProvider,
    audit_records,
    evaluate_hypotheses,
    run_agent,
)

state = run_agent("PbTe thermoelectric zT decoupling", profile=THERMOELECTRIC_PROFILE)
state["audit_table_md"]       # 程序计算的审计表(报告的数值基准)
state["hypotheses"]           # 结构化假说(规范变量 + 阈值)
state["experiment_plan"]      # 实验方案(测量目标均为规范变量)
state["metrics"]["llm_usage"] # token 计量

verdicts = evaluate_hypotheses(state["hypotheses"], {"S": -1.8e-4, "sigma": 1.2e5,
                                                     "kappa": 1.3, "T_K": 350})
```

## 结果缓存

设置 `THERMOLIT_CACHE` 后，模型与检索响应写入 SQLite。模型缓存考虑端点、模型、温度、完整消息和调用参数。命中情况见 `metrics.llm_cache`。

`OpenAlexProvider`、`CrossrefProvider` 与可选 `SciverseAdapter` 均支持 `cache_namespace`、`cache_ttl_seconds` 与 `refresh=True`。命名空间应使用普通标识，不要填入密钥。

## 测试

```bash
python -m unittest discover -s tests -v   # 离线测试,零依赖核心全绿
python eval/real_model_smoke.py           # 合成回放(--live 需可用 key)
```
