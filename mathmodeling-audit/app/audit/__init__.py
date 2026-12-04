"""核心校验逻辑（与 MCP 传输层无关，可单独 import 测试）。"""

from .claims import Claim, audit_claims
from .orphans import scan_orphan_numbers
from .result import CheckItem, CheckReport, Verdict
from .stale import StalePair, scan_stale
from .structure import audit_paper_structure, count_docx_tables
from .tables import verify_tables

__all__ = [
    "Claim",
    "CheckItem",
    "CheckReport",
    "StalePair",
    "Verdict",
    "audit_claims",
    "audit_paper_structure",
    "count_docx_tables",
    "scan_orphan_numbers",
    "scan_stale",
    "verify_tables",
]

__version__ = "0.1.0"
