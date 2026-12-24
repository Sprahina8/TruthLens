"""Public benchmark view. No user manuscript or stored report is read here."""
import json
import os
from pathlib import Path

import streamlit as st
from openai import OpenAI

from match_validation import GROUPS, local_cases, run_ai_trial, run_local_checks, summarize, depth_checks
from validation_samples import SAMPLES
from validation_search import journal_trial, retrieval_summary, fulltext_trial
import chinese_fulltext
from chinese_journals import inventory, index_stamp


def render_benchmark():
    st.caption("分两步看结果。先检查能否找到原论文，再给定来源，检查哪些文字会被标出。小样本用于排查漏检，不能代表整篇论文的查重准确率。")
    match,search,ai,live=st.tabs(["文字规则","公开库检索","语义复测","AI 联测"])
    with live:
        from online_validation import SAMPLE, check_connection, key_notice, notices, run_checks
        st.subheader("稿件审查与图片识别")
        st.write("用模拟稿检查通过率，再用两张通知核对报名日期。最多调用两次 OpenAI，可能产生费用。只发送下方测试材料，不读取个人稿件。")
        live_key=(st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY","")).strip()
        problem=key_notice(live_key)
        if problem:
            st.info(problem)
        endpoint=os.getenv("OPENAI_BASE_URL","https://api.openai.com/v1").rstrip("/")
        if endpoint=="https://api.openai.com/v1":
            st.caption("连接目标为 OpenAI 官方接口。仅检查连接时只读取模型信息，不发送稿件和图片。")
        else:
            st.caption("当前使用自定义服务地址，请确认密钥由对应平台签发。")
        if st.button("仅检查连接",disabled=bool(problem)):
            with st.spinner("正在读取模型信息…"), OpenAI(api_key=live_key,timeout=20,max_retries=0) as client:
                st.info(check_connection(client))
        with st.expander("查看模拟稿和两张通知"):
            st.text(SAMPLE)
            pictures=notices()
            if pictures:
                st.image(list(pictures),caption=["通知 A","通知 B"])
            else:
                st.caption("本机未发现支持的中文字体，仅运行稿件审查。")
        if st.button("运行稿件和图片联测",disabled=bool(problem)):
            st.session_state.pop("live_result",None)
            with st.spinner("正在核对测试材料…"), OpenAI(api_key=live_key,timeout=60,max_retries=0) as client:
                st.session_state.live_result=run_checks(client,pictures)
        if "live_result" in st.session_state:
            st.caption("当前会话最近一次联测")
            for label,result in st.session_state.live_result.items():
                st.write(f"**{label}**　{result}")
    with match:
        rows=local_cases()
        st.subheader("六篇论文，五种写法")
        st.write("从每篇英文摘要选取一句，再构造改写、翻译、带出处的引文和独立对照。每条都与六份固定原句比对。")
        st.markdown("| 场景 | 符合条件 | 检查条件 |\n|---|---|---|\n" + "\n".join(
            f"| {r['场景']} | {r['符合条件']} | {r['检查条件']} |" for r in summarize(rows)))
        st.caption("改写和翻译只看对应来源是否进入近似措辞候选。部分词组逐字相同会单独标出。实际稿件中的引文仍需本人确认。")
        a,b=st.columns(2)
        topic=a.selectbox("选择论文主题",[s.topic for s in SAMPLES])
        group=b.selectbox("选择测试场景",GROUPS,index=1)
        item=next(s for s in SAMPLES if s.topic==topic)
        selected=next(r for r in rows if r["场景"]==group and r["主题"]==topic)
        with st.container(border=True):
            st.markdown("**测试文本**")
            st.text(selected["测试文本"])
            st.markdown(f"**摘要原句**　[{item.authors} · PLOS ONE]({item.link})")
            st.text(item.original)
            st.write(f"对应来源逐字命中 {selected['原来源逐字命中']} / {selected['有效字符']} 个有效字符。"
                     +("已列入近似措辞候选。" if selected["原来源近似候选"] else "未列入近似措辞候选。"))
            if group=="带出处的引文":
                st.write(f"待确认引文重合 {selected['待确认引文字数']} 字，模拟确认后剩余 {selected['确认后剩余命中']} 字。")
        st.caption("原句来自 PLOS ONE 公开摘要，按 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 标注出处。其余写法为本次测试构造。")
        st.download_button("下载 30 条本地比对明细",json.dumps(rows,ensure_ascii=False,indent=2),
                           "TruthLens-本地比对.json","application/json")
    with search:
        fulltexts,_=chinese_fulltext.inventory()
        st.subheader(f"中文开放论文全文 · {len(fulltexts)} 篇")
        st.caption("从每篇已收录文本中段抽取连续 60 个有效字符，不给出题名或关键词。快速筛查找回原文且逐字命中 60 字才计入。该测试不衡量库外论文或改写的识别能力。")
        if st.button("复测中文全文",disabled=not fulltexts):
            with st.spinner("正在核对候选来源及逐字命中范围…"):
                st.session_state.fulltext_trial=(chinese_fulltext.stamp(),fulltext_trial())
        stamp,results=st.session_state.get("fulltext_trial",(None,[]))
        if results and stamp==chinese_fulltext.stamp():
            st.metric("已知来源找回且完整命中",f"{sum(r['找回且完整命中'] for r in results)} / {len(results)}")
            with st.expander("逐篇查看全文复测结果"):
                st.dataframe(results,hide_index=True,width="stretch",
                             column_config={"出处":st.column_config.LinkColumn("原论文",display_text="查看来源")})
        data=json.loads((Path(__file__).parent/"assets"/"retrieval_check.json").read_text(encoding="utf8"))
        st.subheader("本机中文期刊索引")
        abstracts,issues=inventory()
        supplements = sum(not row[2] for row in abstracts.values())
        st.write(f"本机共 {len(issues)} 种期刊、{sum(issues.values())} 期目录、{len(abstracts):,} 条去重摘要，其中 OpenAlex 补充 {supplements:,} 条。")
        st.caption("保留原三篇回归样例，另测 2025 年第六期已收录摘要和每隔 25 条选取的 1 条 OpenAlex 摘要。"
                   "抽样取中段 50 个字符，按关键词检索。前四条内找回相同 DOI 并完整匹配才计入。仅测试已收录内容。")
        if st.button("复测中文索引",disabled=not abstracts):
            with st.spinner("正在逐篇核对期刊摘要与 DOI…"):
                st.session_state.journal_trial_result=(index_stamp(),journal_trial())
        current, checks=st.session_state.get("journal_trial_result",(None,[]))
        if checks and current==index_stamp():
            for label in dict.fromkeys(r["批次"] for r in checks):
                subset=[r for r in checks if r["批次"]==label]
                st.write(f"{label} · 找回 {sum(r['前四条找回并完整命中'] for r in subset)} / {len(subset)}")
            with st.expander("查看逐篇检索明细"):
                st.dataframe(checks,hide_index=True,width="stretch")
        st.subheader("原有三个公开库的检索记录")
        st.caption(f"{data['date']} 联网实测记录 · Crossref、OpenAlex、PLOS。查看本页不会重新发送查询。")
        st.write("每条只用摘要片段提取检索词，每库最多取 12 条候选，按相关性选前 4 条。检索结束后用 DOI 核对来源，三个库找到同一篇只计一次。")
        old=retrieval_summary(data["baseline"])
        new=retrieval_summary(data["rows"])
        def count(records,language):
            subset=[r for r in records if r["语言"]==language]
            return sum(r["选入原文的库"] not in ("未找回","结果不完整") for r in subset),len(subset)
        for column,lang in zip(st.columns(2),("英文","中文")):
            current,size=count(new,lang)
            before,_=count(old,lang)
            column.metric(lang+"样本找回",f"{current} / {size}")
            column.caption(f"调整前 {before} / {size}")
        st.caption("同一批样本用于发现问题和复测。英文样本都来自 PLOS ONE，中文样本来自两本地理学期刊，不能直接比较两种语言的表现。")
        st.dataframe(new,hide_index=True,width="stretch",
                     column_config={"论文":st.column_config.LinkColumn("原论文",display_text="查看来源")})
        st.caption("未找回表示该轮选读中没有对应 DOI。即使其他来源有相同文字，也不算找回原论文。")
        st.download_button("下载调整前后的检索记录",json.dumps(data,ensure_ascii=False,indent=2),
                           "TruthLens-检索记录.json","application/json")
    with ai:
        st.subheader("本地多语言模型 · MiniLM")
        st.write("用相同的 18 条英文改写、英译中和独立句子，对照文字规则。另测 12 条中文改写及同主题对照、6 条表述冲突样例。全部在本机运行。")
        if st.button("运行本地语义复测",type="primary"):
            st.session_state.pop("local_check",None)
            try:
                with st.spinner("在本机复测 36 条句子…"):
                    st.session_state.local_check=run_local_checks()
            except Exception:
                st.warning("无法加载本机模型或推理依赖。未调用在线服务。")
        local=st.session_state.get("local_check",[])
        if local:
            summary=[]
            for name in dict.fromkeys(r["场景"] for r in local):
                batch=[r["结果"] for r in local if r["场景"]==name]
                expected=("未返回相似候选" if "对照" in name else
                          "表述冲突待核" if name=="表述冲突" else "找回对应来源")
                summary.append({"场景":name,"符合":f"{batch.count(expected)} / {len(batch)}","条件":expected})
            st.dataframe(summary,hide_index=True,width="stretch")
            st.caption("未返回候选和识别为冲突分开记录。冲突样例用于调试提示规则，不能推断真实误报率。")
            with st.expander("查看 36 条明细"):
                st.dataframe(local,hide_index=True,width="stretch")
            st.download_button("下载本地语义复测记录",json.dumps(local,ensure_ascii=False,indent=2),
                               "TruthLens-本地语义.json","application/json")
        st.divider()
        st.subheader("长文和双向翻译复测")
        st.caption("将六条英文原句与中文译文反向比对。另在 100 句正文、400 句来源中各放一条对应语句，检查能否定位到指定位置。只用内置样例。")
        if st.button("复测长文和中译英"):
            st.session_state.pop("depth_validation",None)
            try:
                with st.spinner("正在本机比对长文和翻译样例…"):
                    st.session_state.depth_validation=depth_checks()
            except Exception:
                st.warning("本机复测未完成，请检查模型文件和推理依赖。")
        if "depth_validation" in st.session_state:
            st.table([st.session_state.depth_validation])
        st.divider()
        st.subheader("可选的 OpenAI 在线复测")
        st.write("用同一组公开原句，对照 6 条英文改写、6 条中文翻译和 6 条独立句子。点击运行后才会将这些测试文本发送到 OpenAI，可能产生费用。不会读取或上传个人稿件。")
        key=(st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY","")).strip()
        if not key:
            st.info("尚未连接 OpenAI。上方本地模型无需密钥。")
        if st.button("运行 AI 复测",disabled=not key):
            st.session_state.pop("validation_ai_result",None)
            try:
                with st.spinner("正在复核 18 条样本…"),OpenAI(api_key=key,timeout=45,max_retries=0) as client:
                    st.session_state.validation_ai_result=run_ai_trial(client)
            except Exception:
                st.warning("本次复测未完成，请检查密钥、模型权限或网络。未完成的复测不计为漏检。")
        if "validation_ai_result" in st.session_state:
            results,note=st.session_state.validation_ai_result
            st.caption("本次会话最近一次复测。"+note)
            st.dataframe(results,hide_index=True,width="stretch")
            st.download_button("下载 AI 复测明细",json.dumps(dict(note=note,results=results),ensure_ascii=False,indent=2),
                               "TruthLens-AI复测.json","application/json")
