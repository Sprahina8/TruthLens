"""Materials actually used by the matcher and their report provenance."""
from collections import Counter
from html import escape

import streamlit as st
from academic_db import BODY_KINDS, BOOK_EXCERPT, DATA_REPOSITORIES, WIKIS
from source_identity import groups, keys_for, text_key
from chinese_sources import LICENSE, LICENSE_3


LIMITATION = "结果只覆盖下列资料。逐字比对无法识别跨语言翻译。"
EXCERPT_TYPES = tuple(kind for _, kind in WIKIS.values())
ABSTRACT_TYPES = ("报告摘要", "学位论文摘要", "科研文献摘要", "摘要或简介")
BODY_TYPES = ("全文", *BODY_KINDS.values())
DATA_DESCRIPTION = "数据集说明"


def validate_material(text):
    if len(text) > 200000:
        raise ValueError("超过 20 万字符")
    if sum(char.isalnum() for char in text) < 13:
        raise ValueError("少于 13 个有效字符")


def _quality(kind, provider, text, attributed):
    return (kind in BODY_TYPES, provider in DATA_REPOSITORIES and provider != "DataCite",
            bool(text), bool(attributed), len(text))


def candidate_groups(records):
    """Rank once per work, but retain other providers if the first read fails."""
    def quality(r):
        return _quality(r.kind, r.provider, r.full_text or r.abstract, r.attribution)

    return [sorted(group, key=quality, reverse=True)
            for group in groups(records, lambda r: keys_for(r, r.full_text))]


class Materials:
    def __init__(self):
        self.notes = []
        self._items = []

    def __len__(self):
        return len(self._items)

    def add_record(self, record, text):
        validate_material(text)
        keys = keys_for(record, text if record.kind in BODY_TYPES else "")
        meta = dict(title=record.title, kind=record.kind, provider=record.provider, url=record.url)
        if getattr(record,"attribution",""):
            meta["attribution"] = record.attribution
        self._items.append((record.label, text, meta, keys))

    def add_custom(self, name, text, url=""):
        validate_material(text)
        self._items.append((name, text, dict(title=name, kind="自备资料", provider="", url=url),
                            {("body", text_key(text))}))

    def unpack(self):
        sources, links, coverage = [], {}, []
        labels = set()
        notes = self.notes.copy()
        def quality(item):
            _, text, meta, _ = item
            return _quality(meta["kind"], meta["provider"], text, meta.get("attribution"))

        for group in groups(self._items, lambda item: item[3]):
            best = max(group, key=quality)
            name, text, metadata, _ = best
            if len(group) > 1:
                others = dict.fromkeys(item[0] for item in group if item is not best)
                notes.append(f"合并 {len(group)} 条同源记录，采用「{name}」。其他记录为 " + "、".join(others))
            label, number = name, 1
            while label in labels:
                number += 1
                label = f"{name}（{number}）"
            labels.add(label)
            sources.append((label, text))
            if metadata["url"]:
                links[label] = metadata["url"]
            coverage.append(dict(metadata, label=label))
        return sources, links, notes, coverage


def saved_scope(sources, links=None, coverage=None):
    if coverage is not None:
        return coverage
    return [dict(title=name, label=name, kind="类型未记录", provider="", url=(links or {}).get(name, ""))
            for name, _ in sources]


def scope_summary(coverage):
    counts = Counter(item["kind"] for item in coverage)
    parts = [f"摘要 {counts['摘要']} 篇", f"全文 {counts['全文']} 篇"]
    for kind in (*BODY_KINDS.values(), *ABSTRACT_TYPES, DATA_DESCRIPTION, *EXCERPT_TYPES, BOOK_EXCERPT):
        if counts[kind]:
            parts.append(f"{kind} {counts[kind]} 份")
    for kind in ("自备资料","类型未记录"):
        if counts[kind]:
            parts.append(f"{kind} {counts[kind]} 份")
    return " · ".join(parts)


def scope_html(coverage, notes):
    body = ["<p>" + escape(LIMITATION) + "</p>"]
    if any(item["kind"] in EXCERPT_TYPES for item in coverage):
        body.append("<p>本次比对含维基条目开头约 1200 个字符的节选。节选的重合文字也计入总重复率。</p>")
    counts = Counter((item["provider"],item["kind"]) for item in coverage if item["provider"])
    if counts:
        body.append("<table><caption>各来源实际参与比对的资料</caption>"
                    "<thead><tr><th>来源</th><th>文本类型</th><th>份数</th></tr></thead><tbody>")
        for (provider,kind), count in sorted(counts.items()):
            body.append(f"<tr><td>{escape(provider)}</td><td>{escape(kind)}</td><td>{count}</td></tr>")
        body.append("</tbody></table>")
    for item in coverage:
        label = escape(item["title"])
        if item["url"].startswith(("https://","http://")):
            label = f'<a href="{escape(item["url"],quote=True)}" target="_blank" rel="noopener noreferrer">{label}</a>'
        detail = " · ".join(escape(value) for value in (item["provider"],item["kind"]) if value)
        body.append(f"<p>{label} · {detail}</p>")
        if item.get("attribution"):
            license_url = LICENSE_3 if " · CC BY 3.0 · " in item["attribution"] else LICENSE
            body.append(f'<p>{escape(item["attribution"])} · <a href="{license_url}">许可说明</a></p>')
    body.extend("<p>"+escape(note)+"</p>" for note in notes)
    return "".join(body)


def show_scope(coverage, notes, label="本次查重范围"):
    for note in notes:
        if note.startswith("PDF 读取提示") or (note.startswith("参考资料 · ") and "PDF 读取提示" in note):
            st.warning(note)
        elif note.startswith(("中文索引初筛","查重范围 ·","未找到自动候选","PDF ·","扫描图片 ·")):
            st.caption(note)
    problems=("检索失败","不可用","未取得可比对文本","未能读取","读取失败","已跳过指定","已移除")
    if coverage and any(word in note for note in notes for word in problems):
        st.warning("部分资料未能参与比对。已保留其他结果，具体原因见查重范围。")
    st.caption(scope_summary(coverage))
    with st.expander(label):
        st.html(scope_html(coverage, notes))


def is_cached(report):
    return report.get("cached", any("显示本稿上一次成功读取的来源" in n for n in report.get("notes", [])))


def report_rate(report):
    fresh = report.get("fresh")
    if not report:
        return "待检测", "尚无查重记录。"
    if is_cached(report) or not fresh:
        return "未能计算", "本次未取得可比对文本。" + ("详情中可查看本稿上次成功结果。" if is_cached(report) else "")
    if not fresh["total"]:
        return "未能计算", "稿件缺少可比对的有效字符。"
    scope = saved_scope(report.get("sources", []), report.get("links"), report.get("coverage"))
    return f'{fresh["hits"]/fresh["total"]:.2%}', scope_summary(scope)


def render_workbench_scope(report):
    if not report:
        st.caption("联网查重尚未产生结果。")
        return
    # Earlier versions only recorded the cache fallback as a note.
    cached = is_cached(report)
    current_scope = saved_scope(report.get("sources", []), report.get("links"), report.get("coverage"))
    if cached or not report.get("fresh"):
        st.info("本次未取得可比对文本。")
        show_scope([],report.get("notes", []))
    if report.get("fresh"):
        summary = report["fresh"]
        title = "本稿上次成功结果" if cached else "本次检索"
        if summary["total"]:
            st.metric(title+"逐字重复率", f'{summary["hits"]/summary["total"]:.2%}')
            body = summary.get("body")
            if body and body["total"]:
                st.caption(f'正文重复率 {body["hits"]/body["total"]:.2%} · {body["hits"]}/{body["total"]} 字。'
                           + ("排除 " + "、".join(body["excluded"]) if body["excluded"] else "未识别到需排除的区域。"))
        else:
            st.caption("论文正文缺少有效字符，无法计算重复率。")
        show_scope(current_scope, report.get("saved_notes", []) if cached else report.get("notes", []), title+"范围")
        if summary.get("ranking") and summary["total"]:
            by_label={c["label"]:c for c in current_scope}
            rows=[]
            for source in summary["ranking"]:
                item=by_label.get(source["label"],{})
                rows.append({"文献":item.get("title",source["label"]),"范围":item.get("kind","未记录"),
                             "重合字符":source["hits"], "占整稿":f'{source["hits"]/summary["total"]:.2%}',
                             "片段数":source["count"],"出处":item.get("url","")})
            st.markdown("**单篇来源最高重合率 · "+rows[0]["占整稿"]+"**")
            st.caption("同一位置可能命中多篇来源，各行比例不能相加。每篇最多展示前 100 处，统计覆盖全部匹配。")
            st.dataframe(rows,hide_index=True,width="stretch",
                         column_config={"出处":st.column_config.LinkColumn("出处",display_text="原文")})
        if summary.get("chapters"):
            with st.expander("各章节的文字重合情况"):
                st.dataframe([{"章节或段落":c["title"], "起始字符":c["start"]+1, "重合字符":c["hits"],
                               "有效字符":c["total"], "段内重复率":f'{c["hits"]/c["total"]:.2%}'}
                              for c in summary["chapters"]],hide_index=True)
    if report.get("baseline") and report["baseline"]["total"]:
        summary = report["baseline"]
        st.write(f'上一稿来源快照重合率 {summary["hits"]/summary["total"]:.2%}')
        show_scope(saved_scope(report.get("baseline_sources", []), coverage=report.get("baseline_coverage")),
                   [], "上一稿来源快照范围")
