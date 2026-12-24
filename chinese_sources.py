"""Closed registry of local, attributed Chinese text sources."""
import re

LICENSE = "https://creativecommons.org/licenses/by/4.0/"
LICENSE_3 = "https://creativecommons.org/licenses/by/3.0/"
PMC_JOURNALS = {
    "chinjchrom": "Se Pu",
    "chinjhema": "Zhonghua Xue Ye Xue Za Zhi",
    "cjlc": "Zhongguo Fei Ai Za Zhi",
}
WISVORA = {
    "rwsk": "wisvora.org", "jyxb": "wisvora.org",
    "cjst": "ac.wisvora.com", "cjmsr": "ac.wisvora.com", "rwshkx": "ac.wisvora.com",
}
JOURNALS = {
    "eaha": ("人文社科", "东亚人文艺术研究"),
    "eesp": ("工程技术", "工程科学与实践"),
    "life": ("生命科学", "环球生命科学研究"),
    "chinjchrom": ("分析化学", "色谱"),
    "chinjhema": ("血液学", "中华血液学杂志"),
    "cjlc": ("肿瘤学", "中国肺癌杂志"),
    "jyxb": ("教育", "中国现代教育学报"),
    "cjst": ("科学技术", "中国科学与技术学报"),
    "cjmsr": ("医学", "中国医学科学研究"),
    "rwshkx": ("人文社科", "人文与社会科学学刊"),
    "ccl": ("计算语言学", "中国计算语言学大会"),
    "law": ("法学", "华夏法学"),
    "zgfx": ("法学", "中国法学学刊"),
    "jyyjx": ("教育", "教育与教法"),
    "ai": ("人工智能", "人工智能学刊"),
    "rwxk": ("人文社科", "人文学刊"),
    "finance": ("经济管理", "环球经济与管理杂志"),
    "gse": ("工程技术", "环球科学与工程"),
    "jyxk": ("教育", "教育学刊"),
    "ssr": ("人文社科", "环球社科评论"),
    "environment": ("资源环境", "环球资源与环境进展"),
    "sport": ("体育", "环球体育科学杂志"),
    "mathematics": ("数学", "环球数学进展"),
    "fsa": ("食品与农业", "环球食品科学与农业"),
    "nursing": ("护理学", "环球护理学杂志"),
    "nmj": ("医学", "环球护理与医学期刊"),
    "rwsk": ("人文社科", "人文与社会科学学刊"),
    "cds": ("艺术设计", "当代设计研究"),
    "rae": ("建筑与环境", "建筑与环境研究"),
    "zgwxxk": ("文学", "中国文学学刊"),
    "yishu": ("艺术设计", "艺术与设计前沿"),
    "xw": ("新闻传播", "新闻与传播学刊"),
}
GSP_KEYS = frozenset(("finance", "gse", "jyxk", "ssr", "environment", "sport", "life",
                      "mathematics", "fsa", "nursing", "nmj"))
LAW = {
    "2023-1": "06/1-CLJ-23F-1.1",
    "2024-1": "06/2-CLJ-24S-2.1",
    "2024-2": "06/3-CLJ-24SS-2.2",
    "2024-3": "06/4-CLJ-24F-2.3",
    "2025-1": "06/CLJ-2025-Spring-Final",
    "2025-2": "11/Final-CLJ-25-2-B",
}


def issue_url(key, volume):
    if key in ("eesp","eaha") and volume.isdecimal():
        return f"https://ojs.evidencein.com/index.php/{key}/issue/view/{volume}"
    if key == "ccl" and re.fullmatch(r"\d{4}\.ccl-\d+", volume):
        return f"https://aclanthology.org/volumes/{volume}/"
    if key == "law" and volume in LAW:
        return f"https://clj.ac/wp-content/uploads/2025/{LAW[volume]}.pdf"
    if key in GSP_KEYS and volume.isdecimal():
        return f"https://cn.sgsci.org/{key}/issue{volume}/"
    if key in WISVORA and volume.isdecimal():
        return f"https://{WISVORA[key]}/index.php/{key}/issue/view/{volume}"
    if key in PMC_JOURNALS and re.fullmatch(r"(?:19|20)[0-9]{2}",volume):
        name = PMC_JOURNALS[key].replace(" ", "+")
        return f"https://pmc.ncbi.nlm.nih.gov/search/?term=%22{name}%22%5Bjournal%5D+AND+{volume}%5Bpdat%5D"
    if key in ("jyyjx", "ai", "zgfx", "rwxk", "cds", "rae", "zgwxxk", "yishu", "xw") and volume.isdecimal():
        return f"https://ojs.shiharr.com/index.php/{key}/issue/view/{volume}"
    raise ValueError("unknown volume")


def article_url(key, volume, number):
    issue = issue_url(key, volume)
    if not re.fullmatch(r"[1-9]\d*", number):
        raise ValueError("invalid article number")
    if key in PMC_JOURNALS:
        return f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{number}/"
    if key == "ccl":
        return f"https://aclanthology.org/{volume}.{number}/"
    if key == "law":
        return f"{issue}#page={number}"
    return issue.split("/issue")[0] + "/article/view/" + number


def identifier(row):
    key = row.get("journal", "ccl")
    if key in PMC_JOURNALS:
        return "PMC" + row["number"]
    if key == "ccl":
        return row["url"].rstrip("/").split("/")[-1]
    return f"{key}-{row['volume']}-{row['number']}"


def valid_source(row):
    key = row.get("journal", "ccl")
    number = identifier(row).split(".")[-1] if key == "ccl" else row["number"]
    if not all(isinstance(row.get(field,""),str) for field in ("title","authors","doi")):
        return False
    if not all(isinstance(edition.get("doi"),str) for edition in row.get("editions",[])):
        return False
    allowed = (LICENSE, LICENSE_3) if key in PMC_JOURNALS else (LICENSE,)
    return row["license"] in allowed and row["url"] == article_url(key, row["volume"], number)
