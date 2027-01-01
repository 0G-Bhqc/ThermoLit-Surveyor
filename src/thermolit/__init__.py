"""
ThermoLit-Surveyor — 缺口驱动、物理约束的科研文献调研与假说回验框架。

核心设计:在"检索 → 抽取 → 合成"之间插入确定性领域审计层,
报告中的数值由程序计算并标注来源,LLM 仅负责组织与解释。
"""
from thermolit import physics
from thermolit.graph import build_survey_app, run_agent
from thermolit.hypothesis import evaluate_hypotheses
from thermolit.physics import audit_records
from thermolit.profiles.base import DomainProfile
from thermolit.profiles.thermoelectric import THERMOELECTRIC_PROFILE
from thermolit.providers import CrossrefProvider, OpenAlexProvider, SearchProvider

__version__ = "0.7.0"

__all__ = [
    "CrossrefProvider",
    "DomainProfile",
    "OpenAlexProvider",
    "SearchProvider",
    "THERMOELECTRIC_PROFILE",
    "__version__",
    "audit_records",
    "build_survey_app",
    "evaluate_hypotheses",
    "physics",
    "run_agent",
]
