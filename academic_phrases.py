"""Conservative, explainable classification of formulaic manuscript wording.

No manuscript cache. Whole clauses must match; no wildcard for a study subject,
parameter, finding or named entity. This never changes the literal match mask.
"""
import re
import unicodedata

_SUBJECT = r"(?:本研究|本文|本课题|该研究|文章|本论文|本篇论文|我们)?"
_LINK = r"(?:首先|其次|再次|接着|随后|然后|最后|并在最后|并|同时|进而|进一步|在此基础上|此外|因此|为此)?"
_METHOD = (r"(?:文献(?:研究|分析|调查|综述)|问卷调查|调查问卷|访谈|实地调查|案例(?:研究|分析)|"
           r"对比分析|比较分析|描述性统计(?:学)?(?:分析)?|统计学?分析|相关性?分析|回归分析|多元线性回归(?:分析)?|"
           r"固定效应模型|随机效应模型|单因素方差分析|独立样本t检验|配对t检验|卡方检验|"
           r"定性(?:分析)?|定量(?:分析)?|理论分析|实证(?:研究|分析))(?:方法|法)?")
_RULES = (
    ("论文结构说明",r"(?:综上所述|综上|总而言之|总体而言|综上分析|通过上述分析|在此基础上|由此可见|由此可知)"),
    ("通用研究方法",
     rf"以{_METHOD}(?:(?:与|和|及|以及){_METHOD})?(?:为|作为)(?:主要|基本|核心)?(?:的)?研究方法"),
    ("常规统计术语",
     r"(?:(?:多组间|两组间|组间|两组|多组|组内|组间差异)(?:的)?比较(?:均)?采用"
     r"(?:单因素方差分析|独立样本t检验|配对t检验|卡方检验|秩和检验)|"
     r"计量资料以均数标准差表示|计数资料以(?:例数和)?百分比表示)"),
    ("通用背景引入",
     r"(?:随着(?:社会经济|我国经济|经济社会|科学技术|信息技术|互联网技术|现代信息技术|人工智能技术|分子生物学技术)的?"
     r"(?:不断|快速|迅速|飞速|持续)?发展|近年来国内外学者对此进行了大量研究)"),
    ("通用研究方法",
     rf"(?:主要|综合)?(?:采用|使用|运用|利用|选用|通过)(?:了)?(?:以下)?{_METHOD}"
     rf"(?:(?:与|和|及|以及|结合){_METHOD})?(?:相结合|相结合的方法|相结合的研究方法|等方法|方法)?"
     r"(?:(?:对(?:所得|收集到的|调查|相关|实验)?数据)?(?:进行|开展|展开)(?:了)?(?:统计分析|研究|分析|处理))?"),
    ("常规数据处理",
     r"(?:对(?:所得|相关|收集到的|调查|实验)?数据(?:进行|开展)(?:了)?(?:整理和分析|统计分析|分析|处理)|"
     r"(?:采用|使用|利用)(?:spss|excel|stata|r)(?:软件|统计软件)?(?:对数据)?进行(?:统计)?分析)"),
    ("论文结构说明",
     r"(?:简要|详细|主要)?(?:介绍|概述|阐述|说明|讨论|总结|分析|梳理)(?:了)?(?:本文的|本研究的)?"
     r"(?:研究背景(?:和研究意义|与研究意义|与意义|和意义)?|研究意义|研究目的|研究方法|研究内容|"
     r"国内外研究现状|研究结果|主要结论|研究的局限性|本文的不足|研究的不足与展望|全文的主要内容)"),
    ("文献综述衔接",
     r"(?:(?:在|通过)(?:对)?|对)(?:梳理|分析|回顾|查阅)?(?:国内外)?(?:相关|已有|现有)?(?:研究|研究成果|文献)"
     r"(?:进行(?:了)?(?:梳理|综述|回顾|分析)|的基础上|的梳理与分析|的基础之上)"),
    ("文献综述衔接",
     r"(?:综观|纵观|综述|回顾|梳理)(?:国内外|国内|国外)?(?:相关|已有|现有)?(?:研究现状|研究成果|文献)"),
    ("通用研究意义",
     r"(?:具有|具备)(?:了)?(?:一定的|重要的|较强的)?(?:理论|现实|实践|应用)(?:意义|价值)?"
     r"(?:(?:与|和|及)(?:现实|实践|应用|理论))?(?:意义|价值)"),
    ("结论衔接",
     r"(?:提出(?:了)?(?:(?:相应|相关|针对性|具体)的?)?(?:对策(?:与|和)?建议|对策|建议|解决方案)|"
     r"(?:(?:根据|通过|由)(?:以上|上述|前文)(?:的)?分析)?(?:可|可以|能够)?得出(?:以下|如下)(?:主要)?结论|"
     r"(?:根据|通过|由)(?:以上|上述)分析(?:可以)?看出|"
     r"(?:研究结果|研究成果|研究结论|研究发现)?(?:可|可以|能够)?(?:为|以期为)"
     r"(?:(?:今后|后续)的?(?:相关|同类)?|相关的?)研究提供(?:一定的|有益的)?(?:参考|借鉴)|"
     r"(?:研究结果|结果|实验结果|上述结果)(?:表明|显示))"),
    ("局限与展望",
     r"(?:(?:由于|受|受到)(?:研究)?(?:时间|篇幅|条件|样本量)(?:(?:与|和|及)(?:条件|时间|精力|篇幅))?(?:的)?(?:限制|局限)|"
     r"(?:(?:相关|现有|已有)研究)?(?:也|依然|仍然|仍|尚|还)?存在(?:着)?(?:一定的|一些|一定)?(?:不足之处|不足|局限性|局限)|"
     r"(?:在?(?:未来|今后|后续)的?研究中?|(?:可|可以|需要|应|应当)(?:进一步)?(?:扩大样本量|扩大样本规模|开展进一步研究|深入探讨)|"
     r"在?(?:未来|今后|后续)的?研究中?(?:可|可以|需要|应|应当)?(?:进一步)?(?:扩大样本量|扩大样本规模|开展进一步研究|深入探讨))|"
     r"(?:还|仍)?(?:有待|需要)(?:于)?进一步(?:研究|验证|探讨))"),
    ("英文研究惯用语",
     r"(?:(?:this|thepresent)studyhas(?:several|some|certain)limitations|"
     r"thereare(?:several|some)limitationsto(?:this|thepresent)study|limitationsofthisstudy|"
     r"(?:further|more)(?:studies|research)(?:are|is)(?:needed|required)to(?:confirm|validate|verify)these(?:results|findings)|"
     r"(?:inthisstudy)?we(?:used|employed)(?:a)?(?:qualitative|quantitative|mixedmethods)approach|"
     r"(?:the)?(?:results|findings)ofthisstudy(?:show|suggest|indicate)(?:that)?)"),
)
_PATTERNS = [(label,re.compile(rf"(?:{_LINK}{_SUBJECT}|{_SUBJECT}{_LINK})"+expr)) for label,expr in _RULES]
_PUNCT = re.compile(r"[,，。;；:：.!?！？]+")
_SPACE = re.compile(r"\s+")


def common_kind(text):
    if len(text)>260 or "\u2063" in text:
        return ""
    folded = unicodedata.normalize("NFKC",text).casefold()
    if any(c.isdigit() for c in folded):
        return ""
    compact = _SPACE.sub("",folded)
    if not 8<=len(compact)<=130:
        return ""
    parts = [p for p in _PUNCT.split(compact) if p]
    if not 1<=len(parts)<=4:
        return ""
    labels = []
    for part in parts:
        label = next((kind for kind,pattern in _PATTERNS if pattern.fullmatch(part)),None)
        if not label:
            return ""
        labels.append(label)
    return "、".join(dict.fromkeys(labels))


def common_evidence(kind, channel, start, original, source, reference, score, reference_start=None):
    return dict(kind=kind,channel=channel,start=start,original=original,source=source,
                reference=reference,reference_start=reference_start,score=float(score))
