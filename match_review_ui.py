"""Interactive evidence review and the corresponding offline report."""
from html import escape
import streamlit as st

from manuscript_ui import marked, reader
from match_guidance import numeric_alert, trial, reading_span
from report_evidence import highlight
from review_tasks import matches_query, prompt, trial_warnings


def reset_review():
    for key in list(st.session_state):
        if key.startswith("match_review_") or key in ("report_block","evidence_index"):
            del st.session_state[key]


def _toggle(position):
    st.session_state.match_review_done.symmetric_difference_update({position})


def _move(position, mark=None):
    if mark is not None:
        st.session_state.match_review_done.add(mark)
    st.session_state.match_review_target = position


def _clear_filters():
    saved=st.session_state.get("match_report_view",{})
    for key in ("chapter","source","order","query","page","view","filters","target"):
        st.session_state.pop("match_review_"+key,None)
        saved.pop("match_review_"+key,None)
    st.session_state.pop("evidence_index",None)
    saved.pop("evidence_index",None)


def _edit(point, paper, sources, token_k):
    with st.expander("试改这段并在本机复检"):
        st.caption("仅与这一处命中的来源比对。点击复检后才会暂存试改文字，重新提交全文时清空。试改不会替换原稿、改变报告或发送给模型。")
        key = (point.start,point.stop)
        drafts = st.session_state.setdefault("match_review_trials", {})
        left,right=reading_span(paper,point.start,point.stop)
        original = paper[left:right]
        if (left,right)!=key:
            st.caption("试改框补全了命中边界处的数字或符号，原报告仍按实际重合范围计数。")
        prior = drafts.get(key)
        with st.form(f"match_review_form_{point.start}",border=False):
            text = st.text_area("试改文字",value=prior[0] if prior else original,
                                key=f"match_review_text_{point.start}",height=135)
            submitted = st.form_submit_button("复检试改文字")
        if submitted:
            try:
                with st.spinner("正在与该处来源比对…"):
                    result = trial(text,point,sources,token_k)
                drafts[key] = (text,result)
            except ValueError as error:
                st.warning(str(error))
                return
        if key in drafts:
            checked,(hits,total,mask) = drafts[key]
            st.write(f"上次试改命中 {hits}/{total} 个有效字符 · 原片段命中 {point.hits} 字")
            st.html('<div style="white-space:pre-wrap;overflow-wrap:anywhere">'+highlight(checked,mask)+'</div>')
            for warning in trial_warnings(original,checked):
                st.warning(warning)
            st.caption("本次只检查文字重合。仍需核实事实与出处，修改原稿后请重新提交全文。")


def review_ui(points, paper, sources, links, token_k, omitted, tasks):
    done = st.session_state.setdefault("match_review_done", set())
    ordinary = {i for i,p in enumerate(points) if p.common}
    include = not ordinary or st.checkbox(f"将 {len(ordinary)} 处常见表述加入逐条复核",key="match_review_include_common")
    active = set(range(len(points))) if include else set(range(len(points)))-ordinary
    st.caption(f"已复核 {len(done & active)} / {len(active)} 处 · 重叠位置合并展示，复核标记和显示设置不改变重复率。")
    if omitted:
        st.warning(f"超长报告另有 {omitted:,} 条匹配未列入清单。全文标色和重复率已包含这些位置，请按下方来源补查。")
    if not active:
        st.caption("其余文字没有需要逐条复核的重合片段。仍可在上方查看常见表述和来源。")
        return None
    query = st.text_input("搜索重合片段",placeholder="输入原文关键词、修改任务、页码或编号（如 #12）",
                          key="match_review_query",max_chars=200).strip()
    columns = st.columns(3)
    chapters = list(dict.fromkeys(p.chapter for p in points))
    source_ids = sorted({i for p in points for i in p.sources})
    chapter = columns[0].selectbox("按章节筛选",[-1,*range(len(chapters))],
                  format_func=lambda i: "全部章节" if i==-1 else chapters[i],key="match_review_chapter")
    source = columns[1].selectbox("按来源筛选",[-1,*source_ids],
                  format_func=lambda i: "全部来源" if i==-1 else f"{i+1} · {sources[i][0]}",key="match_review_source")
    order = columns[2].selectbox("查看顺序",["原文顺序","优先复核","重合字数从多到少","仅待复核"],key="match_review_order")
    def preview(p,limit=None):
        a,b=reading_span(paper,p.start,p.stop)
        if limit and a+limit<b:
            _,b=reading_span(paper,a,a+limit)
        return paper[a:b]

    visible = [i for i,p in enumerate(points) if i in active and (chapter==-1 or p.chapter==chapters[chapter])
               and (source==-1 or source in p.sources) and (order!="仅待复核" or i not in done)
               and (not query or matches_query(query,f"#{i+1}",preview(p),p.location,p.action,tasks[i][1]))]
    if order=="重合字数从多到少":
        visible.sort(key=lambda i:-points[i].hits)
    if order=="优先复核":
        visible.sort(key=lambda i:(i in done,tasks[i][0],-points[i].hits))
        st.caption("先看数字差异、待核引文和数据出处，再看长段或多来源重合。已复核项排在最后。")
    if not visible:
        st.info("当前筛选下没有匹配片段。请检查关键词、章节、来源或复核状态。")
        st.button("清空筛选",key="match_review_clear",on_click=_clear_filters)
        return None
    filters = (chapter, source, order, include,query)
    if st.session_state.get("match_review_filters") != filters:
        st.session_state.pop("match_review_page", None)
        st.session_state.match_review_filters = filters
    count = len(visible)
    target=st.session_state.pop("match_review_target",None)
    if target in visible:
        pos=visible.index(target)
        if count>100:
            st.session_state.match_review_page=pos//100
    page=0
    entire=visible
    if count>100:
        if st.session_state.get("match_review_page",0)*100 >= count:
            st.session_state.match_review_page = (count-1)//100
        page = st.selectbox("片段分页",range((count+99)//100),
                            format_func=lambda i:f"第 {i*100+1}–{min(count,i*100+100)} 处 / 共 {count} 处",
                            key="match_review_page")
        visible=visible[page*100:page*100+100]

    def label(k):
        idx = visible[k]
        p = points[idx]
        status="已复核" if idx in done else tasks[idx][1]
        return f"#{idx+1} · {status} · {p.hits} 字 · {p.location} · {preview(p,32)}"

    first = visible[0]
    if st.session_state.get("match_review_view") != (filters,first):
        st.session_state.pop("evidence_index", None)
        st.session_state.match_review_view = (filters,first)
    if target in visible:
        st.session_state.evidence_index = visible.index(target)
    current = st.session_state.get("evidence_index", 0)
    # After a citation or review changes the option label, the browser can
    # send its previous display text. Recover the stable report number.
    if not isinstance(current, int):
        number = str(current).partition(" · ")[0]
        st.session_state.evidence_index = next(
            (k for k, idx in enumerate(visible) if number == f"#{idx+1}"), 0
        )
    elif not 0 <= current < len(visible):
        st.session_state.evidence_index = len(visible)-1
    selected = st.selectbox("选中片段", range(len(visible)), format_func=label, key="evidence_index")
    index = visible[selected]
    pos=page*100+selected
    if count>1:
        with st.container(horizontal=True):
            st.button("← 上一处",key="evidence_index_back",disabled=pos==0,
                      on_click=_move,args=(entire[max(0,pos-1)],))
            st.button("下一处 →",key="evidence_index_next",disabled=pos==count-1,
                      on_click=_move,args=(entire[min(count-1,pos+1)],))
            st.caption(f"当前筛选第 {pos+1} / {count} 处")
    point = points[index]
    evidence = [(i,m) for i,m in point.evidence if source==-1 or i==source]
    st.caption(f"{point.location} · 合计 {point.hits} 字 · {len(point.sources)} 个来源")

    def name(k):
        src,match=evidence[k]
        return f"{k+1} · {sources[src][0]} · 来源第 {match.source_start+1}–{match.source_stop} 字"

    preferred=tasks[index][2]
    initial=evidence.index(point.evidence[preferred]) if preferred is not None and point.evidence[preferred] in evidence else 0
    choice = st.selectbox("切换匹配证据", range(len(evidence)), format_func=name,index=initial,
                          key=f"match_review_pair_{index}_{source}") if len(evidence)>1 else 0
    src,m = evidence[choice]
    title,reference = sources[src]
    reader(f"论文第 {m.start+1}–{m.stop} 字",marked(paper,m.start,m.stop),
           f"{title} · 第 {m.source_start+1}–{m.source_stop} 字", marked(reference,m.source_start,m.source_stop))
    warning = numeric_alert(paper,reference,m)
    if warning:
        st.warning(warning)
    if links.get(title,"").startswith(("https://","http://")):
        st.link_button("打开选中片段的来源",links[title])
    st.markdown(f"**{point.action}**　{point.advice}")
    if frame:=prompt(point.action):
        with st.expander("查看写作提纲"):
            st.caption("请根据原始材料填写括号内的内容，只保留有证据的部分。")
            st.write(frame)
    if len(point.sources)>1:
        st.caption("多个来源包含相同表述，建议核对首发版本及实际引用的原始文献。")
    with st.container(horizontal=True):
        st.button("撤销已复核" if index in done else "标记已复核", on_click=_toggle,args=(index,),
                  key=f"match_review_toggle_{index}")
        pending=next((j for j in entire[pos+1:]+entire[:pos] if j not in done),None)
        if pending is not None:
            st.button("复核并看下一处",on_click=_move,args=(pending,index),key="match_review_next")
    _edit(point,paper,sources,token_k)
    return m.start,m.stop,f"#{index+1}"


def _excerpt(text,a,b):
    left,right=reading_span(text,a,b)
    end=min(a+180,b)
    if end<b:
        _,end=reading_span(text,a,end)
        end=min(end,b)
    return (escape(text[left:a])+"<u>"+escape(text[a:end])+"</u>"
            +("…" if end<b else escape(text[b:right])))


def review_html(points, done, paper, sources, omitted, *, chunks=None):
    out = ['<h2 id="review">重复片段与修改建议</h2>',
           f'<p>已复核 {len(done)} / {len(points)} 处。相互重叠的匹配合并展示，复核状态不影响重复率。'
           '下划线标出实际匹配范围，边界处补全数字以便阅读。长段摘录约 180 字，点击编号可定位标色全文。字位以提取文本为准。</p>']
    if omitted:
        out.append(f"<p>另有 {omitted:,} 条匹配未列入清单，全文标色和统计包含所有命中。</p>")
    for first in range(0,len(points),100):
        last=min(first+100,len(points))
        status=tuple(i for i in range(first,last) if i in done)
        previous=chunks.get(first) if chunks is not None else None
        if previous is not None and previous[0]==status:
            out.append(previous[1])
            continue
        part=_review_chunk(points,done,paper,sources,first,last)
        if chunks is not None:
            chunks[first]=(status,part)
        out.append(part)
    return "".join(out)


def _review_chunk(points,done,paper,sources,first,last):
    out=[]
    for index in range(first,last):
        p=points[index]
        n=index+1
        status = "已复核" if index in done else ("常见表述，按需核对" if p.common else "待复核")
        out.append(f'<article id="item-{n}"><b><a href="#spot-{n}">#{n}</a> · {escape(p.location)}'
                   f' · {p.hits} 字 · {status}</b><p>原文　{_excerpt(paper,p.start,p.stop)}</p>'
                   f'<p><strong>{escape(p.action)}</strong>　{escape(p.advice)}</p>')
        if frame:=prompt(p.action):
            out.append(f"<p>写作提纲（按实际证据填写）　{escape(frame)}</p>")
        for i,m in p.evidence:
            title,text = sources[i]
            warning = numeric_alert(paper,text,m)
            if warning:
                out.append(f'<p><strong>数值待核</strong>　{escape(warning)}</p>')
            out.append(f'<p>论文第 {m.start+1}–{m.stop} 字 ↔ <a href="#source-{i}">{escape(title)}</a>'
                       f' 第 {m.source_start+1}–{m.source_stop} 字<br>{_excerpt(text,m.source_start,m.source_stop)}</p>')
        out.append('</article>')
    return "".join(out)


def overview_html(hits,total,retained,counts,chapters,points,done):
    cards = [("全文重复率", f"{hits/total:.2%}"), ("扣除确认引文及文献表后", f"{retained/total:.2%}"),
             ("命中来源", f"{sum(n>0 for n in counts)} / {len(counts)}"),
             ("已复核文字位置", f"{len(done)} / {len(points)}")]
    out = ['<div class="overview">']
    out.extend(f'<div>{name}<strong>{value}</strong></div>' for name,value in cards)
    out.append('</div>')
    top = sorted((i for i,c in enumerate(chapters) if c["hits"]),key=lambda i:-chapters[i]["hits"])[:5]
    if top:
        out.append('<h2>文字重合较多的段落</h2><table><tr><th>按原始命中字数排序，含常见表述，最多五段</th><th>命中 / 有效字符</th><th>段内重合率</th></tr>')
        for i in top:
            c=chapters[i]
            out.append(f'<tr><td><a href="#block-{i}">{escape(c["title"])} · 第 {c["start"]+1} 字起</a></td>'
                       f'<td>{c["hits"]} / {c["total"]}</td><td>{c["hits"]/c["total"]:.1%}</td></tr>')
        out.append('</table>')
    return "".join(out)


def chapter_markup(paper, colors, sections, points, semantic=()):
    """Insert anchors once, independently of highlighting and matching offsets."""
    anchors=[(p.start,f"spot-{n}",f"item-{n}",f"#{n}") for n,p in enumerate(points,1)]
    anchors.extend((row["start"],f"spos-{n}",f"sem-{n}",f"S{n}") for n,row in enumerate(semantic,1))
    anchors.sort(key=lambda a:a[0])
    cursor = 0
    for i,(title,start,end) in enumerate(sections):
        parts = []
        pos = start
        while cursor < len(anchors) and anchors[cursor][0] < end:
            offset,anchor,target,code = anchors[cursor]
            parts.append(highlight(paper[pos:offset],colors[pos:offset]))
            cursor += 1
            parts.append(f'<a class="spot" id="{anchor}" href="#{target}">{code}</a>')
            pos = offset
        parts.append(highlight(paper[pos:end],colors[pos:end]))
        yield f'<h3 id="block-{i}">{escape(title)}</h3><p>{"".join(parts)}</p>'
