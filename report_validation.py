"""Small public, synthetic examples for checking the local report rules."""
from format_profiles import GENERAL, JOURNAL, check_template
from paper_match import compare_passages
from proofreading import audit


def validation_cases():
    source = "在相同条件下重复测量可以观察实验结果的稳定程度"
    rows = []

    def record(group, case, expected, actual, example, material=""):
        rows.append({"类别":group, "样例":case, "预期":expected, "实测":actual,
                     "结果":"符合预期" if expected == actual else "存在差异",
                     "稿件片段":example, "固定比对来源":material})

    for label, text, expected in (
        ("问卷回收率误写", "发出320份问卷，收回286份，回收率为92%。", 1),
        ("问卷回收率正确取整", "发出320份问卷，收回286份，回收率为89.4%。", 0),
        ("两个统计阶段", "摘要\n招募120人。\n结果\n最终纳入108人。", 0),
        ("同一阶段人数冲突", "摘要\n最终纳入120人。\n结果\n最终纳入108人。", 1),
        ("标题跳级", "1 方法\n1.1.1 研究对象", 1),
        ("标题连续", "1 方法\n1.1 研究对象", 0),
        ("关键词偏少", "关键词：课堂；反馈", 1),
        ("关键词在建议范围内", "关键词：课堂；反馈；学习", 0),
    ):
        paragraphs = [(line,"",None,(),None) for line in text.splitlines()]
        formats = set()
        issues = audit(paragraphs, [], format_findings=formats)
        profile = JOURNAL if "关键词" in label else GENERAL
        rules, _ = check_template(profile, paragraphs, b"", "txt")
        category = "格式" if label.startswith(("标题","关键词")) else "内容"
        record(category, label, f"{expected} 项", f"{len(issues)+len(rules)} 项", text)
    for label, paper, materials, expected in (
        ("两份来源重复命中同一段", source, [source,source], len(source)),
        ("低于连续匹配阈值", source[:12], [source], 0),
        ("部分文字相同", source+"本次增加对照实验", [source], len(source)),
    ):
        hits, total, _ = compare_passages(paper,[(str(i),s) for i,s in enumerate(materials)])
        record("查重", label, f"{expected}/{len(paper)} 字", f"{hits}/{total} 字", paper, "\n".join(materials))
    return rows
