"""Conservative, local arithmetic checks for explicitly supported sentences.

No model output is trusted as operands. Each matched sentence must contain the
complete total / passed / rate relationship. Unsupported sentences are skipped.
"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
import re
from typing import Literal


EXAMPLE = "共有10人参加测试，其中8人通过，因此通过率为90%。"
SCOPE = (
    "目前支持同一句中的“共有/共/总计 N 人参加测试/考试/考核，"
    "其中 M 人通过，因此通过率为 P%”。人数使用阿拉伯整数；"
    "按原文百分比的小数位四舍五入比较。跨句数据、中文数字、"
    "近似值、多个群体及其他比例暂不自动判断。"
)

# Full-sentence matching deliberately avoids combining unrelated populations,
# negations, quotations used as counterexamples, or values in other sentences.
_PASS_RATE = re.compile(
    r"(?:本次(?:测试|考试|考核)\s*[，,]?\s*)?"
    r"(?:共有|共|总计)\s*(?P<total>[0-9]{1,12})\s*人\s*"
    r"(?:参加|参与)\s*(?:测试|考试|考核)\s*[，,]\s*"
    r"其中\s*(?P<passed>[0-9]{1,12})\s*人\s*通过\s*[，,]\s*"
    r"(?:因此|所以|故)?\s*通过率\s*(?:为|是|[:：])\s*"
    r"(?P<rate>[0-9]{1,3}(?:\.[0-9]{1,6})?)\s*[%％]"
)


@dataclass(frozen=True)
class NumericCheck:
    quote: str
    status: Literal["match", "mismatch", "invalid"]
    formula: str
    explanation: str


def check_pass_rates(article: str) -> list[NumericCheck]:
    results = []
    # Do not split on '.', which may be part of a decimal percentage.
    for sentence in re.split(r"[。！？；;\r\n]+", article):
        sentence = sentence.strip()
        match = _PASS_RATE.fullmatch(sentence)
        if match is None:
            continue
        total = int(match["total"])
        passed = int(match["passed"])
        claimed = Decimal(match["rate"])
        if total == 0:
            results.append(NumericCheck(sentence, "invalid", "", "总人数为0，无法计算通过率。"))
            continue
        if passed > total or claimed > 100:
            results.append(NumericCheck(
                sentence, "invalid", "",
                "数据范围不合理：通过人数不能超过总人数，通过率不能超过100%。",
            ))
            continue
        with localcontext() as ctx:
            ctx.prec = 50
            calculated = Decimal(passed) / Decimal(total) * 100
            quantum = Decimal(1).scaleb(claimed.as_tuple().exponent)
            rounded = calculated.quantize(quantum, rounding=ROUND_HALF_UP)
            sign = "=" if calculated == rounded else "≈"
            formula = f"{passed} ÷ {total} × 100% {sign} {rounded:f}%"
            if rounded == claimed:
                explanation = (
                    f"原文为{claimed:f}%，按原文小数位四舍五入后与计算结果一致。"
                    "这只验证算术关系，不证明人数数据真实。"
                )
                status = "match"
            else:
                explanation = (
                    f"原文为{claimed:f}%，按原文小数位四舍五入应为{rounded:f}%。"
                    "请核对人数或修改通过率。"
                )
                status = "mismatch"
        results.append(NumericCheck(sentence, status, formula, explanation))
    return results
