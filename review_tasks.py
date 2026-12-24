"""Local review guidance. Evidence offsets and the measured match mask stay intact."""
from html import escape
import re
import unicodedata

from match_guidance import numeric_alert, suggestion, reading_span
from semantic_passages import conflicts

_NUM = re.compile(r"[+−-]?\d+(?:\.\d+)?(?:\s*(?:%|‰|个百分点|万元|亿元|元|人|例|名|小时|分钟|秒|天|个月|年|千克|毫克|克|公里|千米|米|kg|mg|km|cm|mm|ml|ms))?")
_PROMPTS = {
    "核对数据出处": "据〔原始记录或文献及表号〕，在〔时间、对象与样本量〕中，〔指标与单位〕为〔核实后的数值〕。计算口径为〔分母或公式〕。",
    "补充表格来源": "表注可写作「资料来源〔文献及表号〕，统计范围〔对象和时间〕，单位〔单位〕，本表调整〔合并或换算步骤〕」。",
    "说明方法差异": "本研究参考〔文献〕的〔方法〕，针对〔样本特点〕调整了〔参数或步骤〕，理由为〔依据〕。",
    "拆分长段论述": "第一句概括〔原作者的结论与适用条件〕并标注出处。第二句给出〔本研究的证据〕。第三句解释〔一致或不同的原因〕。",
    "补充观点出处": "〔作者、年份〕在〔条件〕下发现〔原观点〕。结合〔本文证据〕，本文进一步认为〔自己的判断〕。",
    "区分观点归属": "〔作者、年份〕提出〔原观点〕。本研究根据〔独立材料〕得出〔自己的判断〕，适用范围为〔条件〕。",
    "核对译文": "〔作者、年份、页码〕指出「〔核实后的译文〕」（〔译者〕译）。〔术语〕在此特指〔范围〕。",
    "核对结论方向": "来源针对〔对象与条件〕报告〔原结论〕。本文的〔指标与方向〕来自〔证据〕，差异可能与〔经核实的条件〕有关。",
    "区分引文与正文": "〔作者〕指出「〔逐字引文〕」〔出处及页码〕。据此，本文结合〔材料〕推断〔自己的结论〕。",
}


def figures(text):
    raw = unicodedata.normalize("NFKC",text).replace("−","-")
    raw = re.sub(r"(?<=\d),(?=\d{3}(?!\d))","",raw)
    return ["".join(m[0].split()) for m in _NUM.finditer(raw)]


def trial_warnings(before, after):
    old,new = figures(before),figures(after)
    if old!=new:
        def show(items):
            return "、".join(x[:24] for x in items[:5]) or "未识别到数字"
        yield f"数字或编号、符号或单位有变化。原文「{show(old)}」，试改「{show(new)}」。请核对原始记录。"
    issue = conflicts(before,after)
    if issue and issue!="数字不同":
        yield f"试改可能改变原意（{issue}），请对照原文确认。"
    if re.search(r"[\[［]\s*\d",before) and not re.search(r"[\[［]\s*\d",after):
        yield "原文的数字引文标记已消失。请检查是否仍需保留出处。"


def semantic_advice(row):
    action,advice = suggestion(row["original"],kind=row["label"])
    if row["label"]=="表述冲突待核":
        issue = conflicts(row["original"],row["reference"])
        if issue=="数字不同":
            action = "核对数据出处"
            left,right = ("、".join(v[:24] for v in figures(row[k])[:5]) for k in ("original","reference"))
            advice = f"论文出现「{left}」，来源出现「{right}」。先核对年份、分母、单位与样本，确认指标相同后再决定是否更正。"
        elif issue:
            advice = issue+"。"+advice
    return action,advice


def prompt(action):
    return _PROMPTS.get(action,"")


def priority(point, warning):
    if warning:
        return 0,"数字写法不同"
    if point.common or point.citation in ("已确认","文献列表"):
        return 4,point.action
    if point.citation:
        return 1,"引文边界待核"
    if point.action in ("补充表格来源","核对数据出处"):
        return 1,point.action
    if point.hits>=80 or len(point.sources)>1:
        return 2,"多来源重合" if len(point.sources)>1 else "长段重合"
    return 3,point.action


def plan(points,paper,sources):
    result=[]
    for p in points:
        # A mismatch may belong to the second source of a merged location.
        first = next((j for j,(i,m) in enumerate(p.evidence)
                      if numeric_alert(paper,sources[i][1],m)),None)
        rank,reason=priority(p,first is not None)
        result.append((rank,reason,first))
    return result


def matches_query(query,code,*parts):
    query=query.strip().casefold()
    if re.fullmatch(r"(?:#|s)\d+",query):
        return code.casefold()==query
    return not query or any(query in s.casefold() for s in parts)


def pending_html(points, tasks, done, semantic, checked):
    rows = [(rank,-p.hits,i,f"item-{i+1}",f"#{i+1}",reason,p.location)
            for i,(p,(rank,reason,_)) in enumerate(zip(points,tasks)) if rank<4 and i not in done]
    rows.extend((0 if r["label"]=="表述冲突待核" else 3,0,i,f"sem-{i+1}",f"S{i+1}",
                 r["label"],f'第 {r["start"]+1} 字 · {r["source"][:50]}')
                for i,r in enumerate(semantic) if i not in checked)
    if not rows:
        return ""
    items="".join(f'<li><a href="#{anchor}">{code} · {escape(reason)}</a>　{escape(location)}</li>'
                  for _,_,_,anchor,code,reason,location in sorted(rows)[:5])
    return '<h2>建议先复核</h2><p>列出最多五项。数字差异和表述冲突优先，语义线索不计入文字重复率。</p><ol>'+items+'</ol>'


def revision_notes(points, paper, sources, drafts):
    lines=["TruthLens · 试改记录", "仅与对应片段的命中来源复检，未替换原稿。修改后请重新核查全文。"]
    for i,p in enumerate(points):
        if (p.start,p.stop) not in drafts:
            continue
        text,(hits,total,_)=drafts[p.start,p.stop]
        a,b=reading_span(paper,p.start,p.stop)
        original=paper[a:b]
        lines.extend(["",f"#{i+1} · {p.location}",p.action+"　"+p.advice,
                      "来源　"+"、".join(sources[j][0] for j in p.sources),
                      "原文　"+original,"试改　"+text,
                      f"原片段命中 {p.hits} 字，试改后命中 {hits}/{total} 个有效字符。",
                      *trial_warnings(original,text)])
    return "\n".join(lines)

