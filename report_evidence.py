from html import escape
from itertools import groupby
from collections import Counter
from review_tasks import semantic_advice, prompt, matches_query
from manuscript_ui import reader, marked
from integrity_review import wording_spans
import streamlit as st

COLORS=["","#ffbbbb","#ffd39a","#ffea8d","#a6d7ff","#dbc0ff","#98ead5","#d6dee9"]
LEGEND="红色为文字重合，橙色为疑似改写或措辞相近，黄色为待核引文，蓝色为已确认引文，紫色为跨语言候选，绿色为表述冲突待核。重叠处优先显示引文和文字命中。"
LEGEND+=" 灰蓝色为常见表述的文字重合。"


def common_panel(literal,similar,hits,total):
    """Show secondary evidence without changing either original rate or citation arithmetic."""
    if not literal and not similar:
        return ""
    count = sum(row["hits"] for row in literal)
    tip = f"常见表述 · 文字重合 {len(literal)} 处（{count} 字），相似线索 {len(similar)} 条。"
    if count and total:
        tip += f"仅排除这些常见用语后，剩余文字重合 {hits-count}/{total} 字（{(hits-count)/total:.2%}）。"
    note = ("仅将完整符合常用句式的片段单列，原始重复率和引文扣除结果保持不变。"
            "具体数据、研究结论及表述冲突仍需核对。若方法或观点来自他人，请保留引用。")
    rows = []
    for item in [*literal,*similar]:
        start = item["start"]
        ref = item.get("reference_start")
        where = f"第 {start+1}–{start+len(item['original'])} 字"
        if ref is not None:
            where += f" · 来源第 {ref+1} 字"
        if item.get("source_count",1)>1:
            where += f" · {item['source_count']} 份来源，列出最长的一处"
        rows.append({"类型":item["channel"],"单列依据":item["kind"],"位置":where,
                     "原文":item["original"],"来源":item["source"],"来源片段":item["reference"]})
    st.write(tip)
    with st.expander("核对常见表述和来源"):
        st.caption(note)
        st.dataframe(rows,hide_index=True,width="stretch")
    out = ["<h2>常见学术用语</h2><p>"+tip+"</p><p>"+note+"</p>"]
    for row in rows:
        out.append("<article>"+"".join(f"<p>{key}　{escape(v)}</p>" for key,v in row.items())+"</article>")
    return "".join(out)


def paint(paper,mask,extra,pairs,candidates,confirmed,common=()):
    colors=bytearray(len(paper))
    def tag(start,stop,color):
        if 0<=start<stop<=len(paper):
            colors[start:stop]=bytes([color])*(stop-start)
    close = {original for _,original,_,_ in pairs}
    if close:
        for i,raw in wording_spans(paper):
            if raw in close:
                tag(i,i+len(raw),2)
    for row in extra.get("semantic",[]):
        i=row["start"]
        tag(i,i+len(row["original"]),{"跨语言重合":5,"表述冲突待核":6}.get(row["label"],2))
    for i,v in enumerate(mask):
        if v: colors[i]=1
    for row in common:
        for i in range(row["start"],row["stop"]):
            if mask[i]:
                colors[i]=7
    for row in extra.get("references",[]):
        if "start" in row:
            tag(row["start"],row["stop"],3)
    for i,c in enumerate(candidates):
        for pos in range(c.start,c.stop):
            if mask[pos]: colors[pos]=4 if i in confirmed else 3
    return colors


def highlight(text,colors):
    parts=[]
    for color,group in groupby(zip(text,colors),key=lambda p:p[1]):
        value=escape("".join(c for c,_ in group))
        if color:
            value=f'<mark style="background:{COLORS[color]};color:#131d30">{value}</mark>'
        parts.append(value)
    return "".join(parts)


def reference_text(row):
    fields=[row["entry"],row["status"]]
    fields.extend(row.get(k,"") for k in ("title","author","year","doi"))
    if "claim" in row:
        fields.append("被引主张　"+row["claim"])
    if "support" in row:
        fields.append("摘要核查　"+row["support"])
        fields.extend([row.get("evidence"),row.get("reason")])
    return "\n".join(s for s in fields if s)


def semantic_summary(stats, pairs):
    if not stats:
        return ""
    counts=Counter(r["label"] for r in pairs)
    kinds=("近义改写","跨语言重合","表述冲突待核")
    caption=" · ".join(f"{k} {counts[k]} 项" for k in kinds)
    st.write(caption)
    per=Counter((r.get("chapter_index"),r["label"]) for r in pairs)
    rows=[]
    for i,c in enumerate(stats["chapters"]):
        rows.append({"章节":c["title"],"起始字":c["start"]+1,
                     "语义覆盖字符":f'{c["covered"]:,} / {c["total"]:,}',"比对片段":c["segments"],
                     **{label:per[i,label] for label in kinds}})
    hint="覆盖字符按本机实际处理的正文位置去重。短行可能未覆盖，在线抽查单独统计。覆盖量不代表查重准确率。"
    with st.expander("按章节查看语义覆盖"):
        st.caption(hint)
        st.dataframe(rows,hide_index=True,width="stretch")
    out=["<h2>分章语义覆盖</h2><p>"+caption+"</p><p>"+hint+"</p>"]
    if rows:
        out.append("<table><tr>"+"".join(f"<th>{key}</th>" for key in rows[0])+"</tr>")
        for row in rows:
            out.append("<tr>"+"".join(f"<td>{escape(str(v))}</td>" for v in row.values())+"</tr>")
        out.append("</table>")
    return "".join(out)


def semantic_item(r):
    action,advice=semantic_advice(r)
    span=f'第 {r["start"]+1}–{r["start"]+len(r["original"])} 字'
    bridge="跨行复核" if any("\n" in r[k] for k in ("original","reference")) else ""
    place=" · ".join(str(v) for v in (r.get("chapter"),r.get("direction"),bridge,span) if v)
    ref=f' · 第 {r["reference_start"]+1}–{r["reference_start"]+len(r["reference"])} 字' if "reference_start" in r else ""
    return (f'{r.get("engine","OpenAI")} · {r["label"]} · {place} · 向量余弦相似度 {r["score"]:.3f}\n'
            f'论文　{r["original"]}\n来源　{r["source"]}{ref}\n{r["reference"]}\n{r["reason"]}'
            f'\n修改建议　{action}。{advice}')


def _step_semantic(pos, mark=None):
    if mark is not None:
        st.session_state.match_review_sem_done.add(mark)
    st.session_state.match_review_sem_target=pos


def semantic_ui(pairs,paper,sources,links,cells):
    state=st.session_state
    done=state.setdefault("match_review_sem_done",set())
    st.caption(f"语义线索 · 已复核 {len(done)} / {len(pairs)} 条 · 仅供人工核对，不计入文字重复率。")
    query=st.text_input("搜索语义线索",placeholder="输入原文、来源或编号（如 S2）",
                        key="match_review_sem_query",max_chars=200).strip()
    a,b=st.columns(2)
    labels=list(dict.fromkeys(r["label"] for r in pairs))
    chapters=list(dict.fromkeys(r.get("chapter","未分章") for r in pairs))
    label=a.selectbox("按语义类型筛选",["全部类型",*labels],key="match_review_sem_label")
    chapter=b.selectbox("按语义章节筛选",["全部章节",*chapters],key="match_review_sem_chapter")
    indices=[i for i,r in enumerate(pairs) if (label=="全部类型" or label==r["label"])
             and (chapter=="全部章节" or chapter==r.get("chapter","未分章"))
             and matches_query(query,f"S{i+1}",r["original"],r["source"],r["reference"])]
    indices.sort(key=lambda i:pairs[i]["label"]!="表述冲突待核")
    count=len(indices)
    if not count:
        st.info("没有匹配的语义线索，请检查关键词、类型和章节。")
        return None
    filters=(query,label,chapter)
    if state.get("match_review_sem_filters")!=filters:
        state.pop("match_review_sem_page",None)
        state.match_review_sem_filters=filters
    target=state.pop("match_review_sem_target",None)
    page=0
    if count>10:
        if target is not None:
            state.match_review_sem_page=target//10
        page=st.selectbox("语义候选页",range((count+9)//10),key="match_review_sem_page",
                          format_func=lambda i:f"第 {i*10+1}–{min(i*10+10,count)} 项 / 共 {count} 项")
    batch=indices[page*10:page*10+10]
    if state.get("match_review_sem_index") not in batch or target is not None:
        state.match_review_sem_index=indices[target] if target is not None else batch[0]
    i=st.selectbox("选中语义线索",batch,key="match_review_sem_index",
                   format_func=lambda k:f'S{k+1} · {pairs[k]["label"]} · {pairs[k]["original"][:36]}')
    pos=indices.index(i)
    if count>1:
        with st.container(horizontal=True):
            st.button("← 上一条",disabled=pos==0,on_click=_step_semantic,args=(pos-1,),key="match_review_sem_back")
            st.button("下一条 →",disabled=pos==count-1,on_click=_step_semantic,args=(pos+1,),key="match_review_sem_next")
            st.caption(f"当前筛选第 {pos+1} / {count} 条")
    row=pairs[i]
    start=row["start"]
    end=start+len(row["original"])
    places=[name for a,b,name in cells if a<end and b>start]
    where=" 至 ".join(dict.fromkeys(places[:1]+places[-1:])) or row.get("chapter","正文")
    title=row["source"]
    ref=row["reference"]
    source=next((text for name,text in sources if name==title),None)
    offset=row.get("reference_start")
    right=escape(ref)
    location=""
    if source is not None and offset is not None and source[offset:offset+len(ref)]==ref:
        right=marked(source,offset,offset+len(ref))
        location=f" · 第 {offset+1}–{offset+len(ref)} 字"
    reader(f"S{i+1} · {where} · 第 {start+1}–{end} 字",marked(paper,start,end),title+location,right)
    st.caption(f'{row["label"]} · 相似度 {row["score"]:.3f} · {row["reason"]}')
    action,advice=semantic_advice(row)
    st.write(f"**{action}**　{advice}")
    if frame:=prompt(action):
        with st.expander("查看写作提纲"):
            st.write(frame)
    if links.get(title,"").startswith(("https://","http://")):
        st.link_button("打开当前线索的来源",links[title])
    with st.container(horizontal=True):
        st.button("撤销语义复核" if i in done else "标记语义已复核",on_click=done.symmetric_difference_update,
                  args=({i},),key=f"match_review_sem_toggle_{i}")
        pending=next((k for k in [*range(pos+1,count),*range(pos)] if indices[k] not in done),None)
        if pending is not None:
            st.button("复核并看下一条",on_click=_step_semantic,args=(pending,i),key="match_review_sem_advance")
    with st.expander("本页语义线索明细"):
        for k in batch:
            st.text(f"S{k+1} · "+semantic_item(pairs[k]))
    return start,end,f"S{i+1}"


def review_panel(extra, *, inline=False):
    if not extra:
        return ""
    out=[]
    if "body" in extra:
        body=extra["body"]
        value=f'{body["hits"]/body["total"]:.2%}' if body["total"] else "未能计算"
        caption=f'{extra["mode"]} · 正文命中 {body["hits"]}/{body["total"]} 字。'
        caption+="排除 "+"、".join(body["excluded"]) if body["excluded"] else "未识别到需排除的区域。"
        st.metric("正文重复率",value)
        st.caption(caption)
        out.extend([f"<h2>正文重复率 {value}</h2>",f"<p>{escape(caption)}</p>"])
    for note in extra["notes"]:
        st.info(note)
        out.append("<p>"+escape(note)+"</p>")
    out.append(semantic_summary(extra.get("semantic_stats"),extra["semantic"]))
    internal,samples=extra["internal"]
    sections=[
        (f"论文内部重复 · 后续出现的 {internal} 字",
         [f"首次在第 {a+1} 字，再次在第 {b+1} 字\n{snippet}" for a,b,snippet in samples],
         "按连续 13 字定位，最多列出 40 个重复窗口。内部重合不加入外部重复率。"),
        ("语义与跨语言候选",
         [semantic_item(r) for r in extra["semantic"]],
         "余弦相似度用于筛选和排序。请核对含义与引用，不会因此提高重复率。"),
        ("参考文献与主张核查",[reference_text(r) for r in extra["references"]],"请核对版本、出处和论文全文。")]
    for index,(title,items,hint) in enumerate(sections):
        if index==0 and "附加检查" in extra.get("incomplete",()):
            continue
        if not items and index: continue
        if index==1 and inline:
            done=st.session_state.get("match_review_sem_done",set())
            out.append(f'<h2 id="semantic">{title}</h2><p>已复核 {len(done)} / {len(items)} 条。{hint}</p>')
            for j,item in enumerate(items):
                n=j+1
                status="已复核" if j in done else "待复核"
                frame=prompt(semantic_advice(extra["semantic"][j])[0])
                out.append(f'<article id="sem-{n}"><a href="#spos-{n}">S{n} · 定位原文</a>　{status}'
                           f'<p>{escape(item)}</p><p>写作提纲（按实际证据填写）　{escape(frame)}</p></article>')
            continue
        out.append("<h2>"+title+"</h2><p>"+hint+"</p>")
        with st.expander(title,expanded=bool(items) and index==1):
            st.caption(hint)
            for j,item in enumerate(items):
                st.text(item)
                out.append("<article><p>"+escape(item)+"</p>")
                if index==2:
                    url=extra["references"][j].get("url")
                    if url:
                        st.link_button("打开 DOI 记录",url)
                        out.append(f'<a href="{escape(url,quote=True)}">打开 DOI 记录</a>')
                st.divider()
                out.append("</article>")
    return "".join(out)
