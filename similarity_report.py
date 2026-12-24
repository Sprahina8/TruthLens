from html import escape
from bisect import bisect_right

from manuscript_ui import marked, reader, choose
from match_guidance import review_points, common_literals
from match_review_ui import review_ui, review_html, chapter_markup, overview_html
from paper_match import compare_passages
from semantic_passages import conflicts
from plagiarism_skill import citation_matches, FUZZY_THRESHOLD
from source_scope import saved_scope, scope_html, scope_summary

import streamlit as st


from report_export import HEAD, downloads
from report_evidence import paint, highlight, review_panel, common_panel, semantic_ui, LEGEND
from review_tasks import plan, pending_html, revision_notes
from paper_sections import sections
from bibliography_review import review_bibliography


def citation_review(paper, mask, hits, total, bibliography=None, scope_note=""):
    bib_hits, candidates = citation_matches(paper, mask, bibliography)
    spans = [(c.start,c.stop,c.reason) for c in candidates]
    state = st.session_state
    if "confirmed_citations" not in state or spans != state.get("match_candidate_spans"):
        previous = state.get("match_confirmed_spans", set())
        state["confirmed_citations"] = [i for i,span in enumerate(spans) if span in previous]
    state.match_candidate_spans = spans
    confirmed = []
    if candidates:
        st.subheader("确认引文")
        st.caption("请先核对出处，再勾选确属引用的重合文字。未确认的片段仍计入重复率。")
        def label(i):
            c = candidates[i]
            return f"第 {c.start+1} 字 · {c.reason} · {paper[c.start:c.stop][:55]}"
        confirmed = st.multiselect("已核实的引用片段", range(len(candidates)), format_func=label,
                                   key="confirmed_citations", placeholder="选择已核实的片段，可多选")
        with st.expander(f"查看全部 {len(candidates)} 处候选引文"):
            st.dataframe([{"起始位置":c.start+1, "重合字符":c.hits, "依据":c.reason,
                           "原文及上下文":paper[max(0,c.start-12):c.stop+20]} for c in candidates], hide_index=True)
    state.match_confirmed_spans = {spans[i] for i in confirmed}
    cited = sum(candidates[i].hits for i in set(confirmed))
    retained = hits - bib_hits - cited
    a,b = st.columns(2)
    a.metric("去除已确认引文和文献列表后", f"{retained/total:.2%}")
    b.metric("已确认引文重合率", f"{cited/total:.2%}")
    detail = (f"总命中 {hits} 字，扣除文献列表重合 {bib_hits} 字、已确认引文重合 {cited} 字，"
              f"剩余 {retained} 字。分母仍为全文 {total} 个有效字符。来源和分段统计保留全部命中。" + scope_note)
    st.caption(detail)
    out = [f"<h2>去除已确认引文和文献列表后 {retained/total:.2%}</h2>",
           f"<p>已确认引文重合率 {cited/total:.2%}。{detail}</p>"]
    chosen = set(confirmed)
    for i,c in enumerate(candidates):
        status = "已确认引用" if i in chosen else "待核实"
        out.append(f"<p>{status} · 第 {c.start+1} 字 · {c.hits} 字重合 · {escape(paper[c.start:c.stop])}</p>")
    return "".join(out), candidates, set(confirmed), retained


def review_layout(state,paper,sources,findings,mask,cells,candidates,confirmed,bibliography,extra,pairs):
    """Reuse only the current tab's immutable match snapshot. Never cache widgets."""
    snapshot=(paper,sources,findings,mask,cells,pairs,extra.get("semantic"),extra.get("references"))
    key=(bibliography,frozenset(confirmed))
    previous=state.get("match_review_layout")
    if previous and previous[0]==key and all(a is b for a,b in zip(previous[1],snapshot)):
        return previous[2]
    state.pop("match_review_layout",None)
    points=review_points(paper,findings,mask,cells,candidates,confirmed,bibliography)
    literal=common_literals(points,paper,sources)
    colors=paint(paper,mask,extra,pairs,candidates,confirmed,literal)
    tasks=plan(points,paper,sources)
    blocks=[]
    chapters=[]
    for title,start,end in sections(paper):
        size=sum(c.isalnum() for c in paper[start:end])
        if size:
            matched=sum(mask[start:end])
            chapters.append(dict(title=title,start=start,hits=matched,total=size))
            blocks.append((f"{title} · 第 {start+1}–{end} 字 · {matched}/{size}（{matched/size:.1%}）",start,end))
    markup="".join(chapter_markup(paper,colors,blocks,points,extra.get("semantic",())))
    chunks={} if sum(len(p.evidence) for p in points)<=12000 else None
    value=points,literal,colors,tasks,blocks,chapters,markup,chunks
    state["match_review_layout"]=(key,snapshot,value)
    return value


def render_details(paper, sources, report, mask, counts, notes, links, integrity=((), ()), coverage=None, *, token_k=0, extra=None,cells=()):
    hits,total,findings = report
    rule = (f"中英文词元匹配，连续至少 {token_k} 个相同词元（中文按字、英文按词）" if token_k else
            "逐字匹配，连续至少 13 个相同有效字符")
    rule += "。忽略空白、标点和英文大小写。总重复率按有效字符计，包含引文，仅覆盖本次资料。"
    pages = bool(cells and cells[0][2].startswith("PDF 第"))
    if cells and not pages:
        table_total = sum(ch.isalnum() for a,b,_ in cells for ch in paper[a:b])
        table_hits = sum(sum(mask[a:b]) for a,b,_ in cells)
        rule += f"其中表格命中 {table_hits}/{table_total} 个有效字符，不跨单元格匹配。"
    st.caption(rule)
    bibliography, scope_note, extra = review_bibliography(paper,sources,mask,token_k,extra)
    citation_html, candidates, confirmed, retained = citation_review(paper,mask,hits,total,bibliography,scope_note)
    points,literal,colors,tasks,blocks,chapters,markup,chunks=review_layout(
        st.session_state,paper,sources,findings,mask,cells,candidates,confirmed,bibliography,extra or {},integrity[0])
    similar = (extra or {}).get("common",[]) + (extra or {}).get("semantic_stats",{}).get("common",[])
    common_html = common_panel(literal,similar,hits,total)
    largest = max(counts,default=0)
    a,b = st.columns(2)
    a.metric("单一来源最高重合率",f"{largest/total:.2%}")
    b.metric("命中来源",f"{sum(bool(n) for n in counts)} / {len(counts)}")
    st.caption("各来源占比均以整篇论文的有效字符为分母。同一处可能命中多篇，来源占比不能直接相加。")
    ranking = sorted(zip(findings,counts),key=lambda pair:-pair[1])
    rows=[{"来源":name,"重合字符":n,"占全文":f"{n/total:.2%}"} for (name,_,_),n in ranking if n]
    if rows:
        with st.expander("各来源的重合字数与占比"):
            st.dataframe(rows,hide_index=True)
    missing = [i for i,(_,count,matches) in enumerate(findings) if count>len(matches)]
    omitted = sum(findings[i][1]-len(findings[i][2]) for i in missing)
    semantic=(extra or {}).get("semantic",[])
    done=st.session_state.setdefault("match_review_done",set())
    checked=st.session_state.setdefault("match_review_sem_done",set())
    focus=None
    if points or semantic:
        st.subheader("重复片段与修改建议")
        urgent=sum(rank<2 and i not in done for i,(rank,_,_) in enumerate(tasks))
        conflicts_left=sum(r["label"]=="表述冲突待核" and i not in checked for i,r in enumerate(semantic))
        if urgent or conflicts_left:
            st.caption(f"建议先核对　数据、表格或引文 {urgent} 处 · 语义冲突 {conflicts_left} 条。两类线索可能指向同一位置。")
        mode="文字重合" if points else "语义线索"
        if points and semantic:
            mode=st.radio("选择复核内容",["文字重合","语义线索"],horizontal=True,
                          format_func=lambda s:f"{s} · {len(points) if s=='文字重合' else len(semantic)}",
                          key="match_review_mode",label_visibility="collapsed")
        if mode=="语义线索":
            focus=semantic_ui(semantic,paper,sources,links,cells)
        else:
            focus=review_ui(points,paper,sources,links,token_k,omitted,tasks)
        drafts=st.session_state.get("match_review_trials",{})
        if drafts:
            st.download_button(f"下载试改记录（{len(drafts)} 处）",revision_notes(points,paper,sources,drafts).encode("utf-8-sig"),
                               "TruthLens-试改记录.txt","text/plain",key="match_review_notes",on_click="ignore")
            st.caption("试改记录含原文和暂存的试改文字，单独保存在本机。正式报告不含试改文字。")
    if missing:
        more = st.expander("按来源补查完整匹配",on_change="rerun",key="match_review_expand")
        if more.open:
            with more:
                src = st.selectbox("选择补查来源",missing,format_func=lambda i:sources[i][0])
                name,source = sources[src]
                result,_,_ = compare_passages(paper,[sources[src]],detailed=True,by_token=bool(token_k),
                                               fixed_k=token_k,evidence_limit=len(paper))
                matches = result[2][0][2]
                k = st.number_input("匹配序号",1,len(matches),value=1,key=f"match_review_extra_{src}")
                m = matches[k-1]
                reader(f"论文第 {m.start+1}–{m.stop} 字",marked(paper,m.start,m.stop),
                       f"{name} · 第 {m.source_start+1}–{m.source_stop} 字",marked(source,m.source_start,m.source_stop))
    st.subheader("分段定位")
    st.caption(LEGEND)
    with st.expander("各章节与段落的重合率"):
        st.dataframe([{"章节":c["title"],"起始字":c["start"]+1,"命中字数":c["hits"],
                       "重合率":100*c["hits"]/c["total"]} for c in sorted(chapters,key=lambda c:-c["hits"])],
                     column_config={"重合率":st.column_config.ProgressColumn("重合率",min_value=0,max_value=100,
                                    format="%.2f%%")},hide_index=True)
    if focus is not None and st.session_state.get("match_review_focus") != focus:
        st.session_state.report_block = max(0,bisect_right([b[1] for b in blocks],focus[0])-1)
        st.session_state.match_review_focus = focus
    index=st.selectbox("查看原文位置",range(len(blocks)),format_func=lambda i:blocks[i][0],
                       key="report_block")
    if index is not None:
        _,start,end=blocks[index]
        if focus and start<=focus[0]<end:
            left,right,code=focus
            st.caption(f"当前 {code} · 第 {left+1}–{right} 字 · 方框内为选中片段，前后各展示最多 160 字。")
            def fragment(a,b):
                return highlight(paper[a:b],colors[a:b])
            st.html('<div style="white-space:pre-wrap;overflow-wrap:anywhere;line-height:2;max-height:24rem;overflow:auto">'
                    +fragment(max(0,left-160),left)+'<span style="outline:2px solid #8195ec;outline-offset:2px">'
                    +fragment(left,right)+'</span>'+fragment(right,right+160)+'</div>')
            with st.expander("展开所在分段全文"):
                st.html('<div style="white-space:pre-wrap;overflow-wrap:anywhere">'+highlight(paper[start:end],colors[start:end])+'</div>')
        else:
            st.html('<div style="white-space:pre-wrap;max-height:28rem;overflow:auto">'+highlight(paper[start:end],colors[start:end])+'</div>')
    panel = review_panel(extra,inline=True)
    nav = '<a href="#fulltext">标色全文</a>　<a href="#sources">来源明细</a>　<a href="#scope">查重范围</a>'
    if semantic:
        nav = '<a href="#semantic">语义线索</a>　'+nav
    if points:
        nav = '<a href="#review">重复片段与修改建议</a>　'+nav
    output=[HEAD,
            '<h1 id="top">TruthLens 论文查重报告</h1><nav>'+nav+'</nav>',
            overview_html(hits,total,retained,counts,chapters,points,done),
            pending_html(points,tasks,done,semantic,checked),
            f'<p>本次资料范围内重合率 {hits/total:.2%}（{hits}/{total}），单一来源最高 {largest/total:.2%}。</p>',
            '<p>'+rule+'</p>',citation_html,common_html]
    if points:
        output.append(review_html(points,done,paper,sources,omitted,chunks=chunks))
    output.append('<h2 id="fulltext">分段定位</h2><p>'+LEGEND+'</p>')
    output.append(markup)
    output.append(panel)
    coverage = saved_scope(sources, links, coverage)
    output.append('<h2 id="scope">本次查重范围</h2><p>'+escape(scope_summary(coverage))+'</p>')
    output.append(scope_html(coverage, notes))
    output.append('<h2 id="sources">比对来源</h2>')
    for i in sorted(range(len(findings)),key=lambda i:-counts[i]):
        (name,count,_),n = findings[i],counts[i]
        link=links.get(name)
        label=escape(name)
        if link and link.startswith(('https://','http://')):
            label=f'<a href="{escape(link,quote=True)}">{label}</a>'
        output.append(f'<p id="source-{i}">{label} · {count} 处 · {n} 字 · {n/total:.2%}</p>')
    pairs, flags = integrity
    st.subheader("措辞与引文复核")
    hint = (f"按连续三字符片段计算措辞相似度（Jaccard ≥ {FUZZY_THRESHOLD:.0%}）。按原句、跨行和长句片段寻找对应原文，展示相似度最高的 30 对。"
            "仅供人工复核，相似度不会额外计入重复率。")
    st.caption(hint)
    output.extend(["<h2>措辞与引文复核</h2>", "<p>"+escape(hint)+"</p>"])
    for name, original, reference, score in pairs:
        difference = conflicts(original,reference)
        warning = f"请核对原意，两句可能存在差异（{difference}）。" if difference else ""
        with st.expander(f"句子相似度 {score:.1%} · {original[:45]}"):
            if warning:
                st.warning(warning)
            st.text("论文："+original)
            st.text("来源："+name+"\n"+reference)
        output.append(f"<p>句子相似度 {score:.1%}<br>论文："+escape(original)+"<br>来源："+escape(name)+"<br>"+escape(reference)+"</p>")
        if warning:
            output.append("<p><b>"+escape(warning)+"</b></p>")
    for flag in flags:
        st.write(flag)
        output.append("<p>"+escape(flag)+"</p>")
    if "措辞复核" in (extra or {}).get("incomplete",[]):
        st.caption("本次措辞复核未完成，请重新检测。")
    elif not pairs and not flags:
        st.caption("本次未发现符合上述规则的复核项。")
    html="".join(output)+"</body></html>"
    downloads(html)
    return html,dict(hits=hits,total=total,retained=retained,chapters=chapters,
                     common_hits=sum(row["hits"] for row in literal),common_similar=len(similar),
                     locations=len(points),reviewed=len(done),omitted=omitted,
                     semantic_count=len(semantic),semantic_reviewed=len(checked),
                     body=(extra or {}).get("body"),rule=rule)
