import os
import streamlit as st
from openai import OpenAI

from paper_sections import body_stats, internal_matches
from citation_audit import audit_references
from semantic_review import semantic_review
from local_semantic import local_review
from discovery import QUICK_LIMIT, DEEP_LIMIT

COMBINED = "自动检索并合并指定资料"
ONLY = "只查指定资料"
CUSTOM_DEFAULT = "有指定资料时只查指定，否则自动检索"


def settings():
    mode=st.selectbox("查重模式",["快速查重","深度查重","自定义查重"],key="match_mode")
    deep=mode=="深度查重"
    custom=mode=="自定义查重"
    st.caption({"快速查重":f"自动检索时比对全部本机指纹候选，关键词检索每库选读最多 {QUICK_LIMIT} 篇。",
                "深度查重":f"自动检索时比对全部本机指纹候选，关键词检索每库选读最多 {DEEP_LIMIT} 篇，并按章节补查。默认在本机复核近义改写和中英翻译，无需密钥。",
                "自定义查重":"可使用指定资料，单独配置章节检索、正文范围与在线复核。"}[mode])
    return mode,deep,custom


def optional_checks(mode,deep,custom):
    choices=([CUSTOM_DEFAULT] if custom else [])+[COMBINED,ONLY]
    scope=st.radio("查重范围", choices, horizontal=True,
                   key="custom_scope" if custom else "paper_scope")
    offline=st.checkbox("仅用本机资料查重（不联网）",key="paper_offline",
                  help="仅用本机全文、摘要与指定资料，跳过在线检索、DOI 核验和在线模型。手动检索独立运行。")
    more=st.checkbox("补充检索参考文献和正文关键词",key="paper_extended",
                     help="发送最多 3 条文末条目或 DOI 到 Crossref，发送最多 3 组句子关键词到 OpenAlex。")
    chapters=deep
    include=ai=verify=local=False
    cross=True
    if custom:
        chapters=st.checkbox("按章节扩展检索",key="paper_chapters")
        include=st.checkbox("正文统计包含附录和致谢",key="paper_include")
    if deep or custom:
        st.session_state.setdefault("paper_local",True)
        st.session_state.setdefault("paper_cross",True)
        local=st.checkbox("本地语义复核（近义改写与翻译）",key="paper_local")
        st.caption("本机逐段检查正文，合并相邻中文短行和断句，跳过参考文献。自动检索从中文全文重叠片段中补选最多 8 篇全文，另按章节和语言补选最多 24 条期刊摘要。语义线索单独展示，不计入逐字重复率。")
        cross=st.checkbox("包含中英文跨语言候选",key="paper_cross")
        verify=st.checkbox("核查参考文献的 DOI、题名、作者和年份",key="paper_verify")
        ai=st.checkbox("另用 OpenAI 在线复核",key="paper_ai")
        st.caption("引用核查向 Crossref 发送最多 8 条文末记录。可选在线复核向 OpenAI 发送最多 96 段正文和 384 条来源片段，可能产生费用。两项同时开启时，另核对编号引用的主张与摘要。")
    st.caption("勾选仅用本机资料后，将跳过全部联网选项。否则自动检索会向文献库发送学科和待查稿检索词。深度检索或扩展检索还会发送文末条目及最多 9 组正文词组。"
               "选择「只查指定资料」会跳过自动和补充检索。读取手动选中的在线文献及另选的在线核验仍需联网。")
    if custom:
        st.caption("自定义默认只比对已指定的资料，可另勾选补充检索。未指定资料时自动检索。仅本机模式跳过全部联网选项。上方手动检索独立运行。")
    allow_search=not offline and scope!=ONLY
    return dict(mode=mode,scope=scope,deep=chapters and allow_search,include=include,local=local,ai=ai and not offline,
                verify=verify and not offline,cross=cross,extended=more and allow_search,offline=offline)


LOCAL_ERROR="本地模型未能运行，请检查模型文件和推理依赖。文字比对结果已保留，未自动转为在线复核。"


def local_pass(paper,sources,options,result):
    """Run only local verification. A failed retry leaves the previous report intact."""
    with st.spinner("正在本机逐段复核正文和来源…",show_time=True):
        status=st.empty()
        def progress(targets,count,current,total):
            status.caption(f"正文 {targets:,} 段 · 已比对来源片段 {count:,} 条 · 当前来源 {current}/{total}")
        try:
            stats={}
            rows,note=local_review(paper,sources,options["cross"],options["include"],
                                    cache=options.get("semantic_cache"),stats=stats,progress=progress)
        except Exception:
            if LOCAL_ERROR not in result["notes"]:
                result.setdefault("incomplete",[]).append("本地语义复核")
                result["notes"].append(LOCAL_ERROR)
            return False
        finally:
            status.empty()
    if LOCAL_ERROR in result["notes"]:
        result["notes"].remove(LOCAL_ERROR)
        result["incomplete"].remove("本地语义复核")
    result["semantic"]=rows
    result["semantic_stats"]=stats
    result["notes"].append(note)
    if stats.get("reused"):
        result["notes"].append(f'本次复用了 {stats["reused"]:,} 条未变化的来源片段向量。正文与来源的相似度已重新计算。')
    return True


def investigate(paper,sources,mask,k,options):
    result=dict(mode=options["mode"],include_tail=options["include"],notes=[],semantic=[],references=[])
    if options.get("offline"):
        result["notes"].append("本次查重仅使用本机资料，未调用在线检索或在线模型。")
    if sources:
        result["body"]=body_stats(paper,sources,mask,k,options["include"])
    result["internal"]=internal_matches(paper,include_tail=options["include"])
    if options.get("local") and sources:
        local_pass(paper,sources,options,result)
    elif options.get("local"):
        result["notes"].append("没有可比对的来源，本次未进行本地语义复核。")
    key=(st.session_state.get("connection_key") or os.getenv("OPENAI_API_KEY","")).strip()
    client=None
    try:
        if options["ai"]:
            if key:
                with st.spinner("正在抽查语义相近的句子…"):
                    try:
                        client=OpenAI(api_key=key,timeout=35,max_retries=0)
                        if sources:
                            online,note=semantic_review(client,paper,sources,options["cross"],options["include"],
                                                       common=result.setdefault("common",[]))
                            local={(r["start"],r["source"],r["reference"]):r for r in result["semantic"]}
                            for row in online:
                                k=(row["start"],row["source"],row["reference"])
                                if k in local and local[k]["label"]=="表述冲突待核":
                                    continue
                                if k in local:
                                    for field in ("chapter","chapter_index","reference_start"):
                                        if field in local[k]:
                                            row[field]=local[k][field]
                                row["engine"]="本地与 OpenAI · 显示在线分数" if k in local else "OpenAI"
                                local[k]=row
                            result["semantic"]=list(local.values())
                            note="OpenAI · "+note
                        else:
                            note="缺少来源文本，跳过语义相似检查。"
                        result["notes"].append(note)
                    except Exception:
                        result.setdefault("incomplete",[]).append("在线语义复核")
                        result["notes"].append("AI 语义复核未完成，请检查模型权限或网络。已保留本地结果。")
            else:
                result.setdefault("incomplete",[]).append("在线语义复核")
                result["notes"].append("在线 AI 复核未执行。请在侧栏连接设置中填写 OpenAI API Key 后重试。")
        if options["verify"]:
            with st.spinner("正在核查参考条目与编号引用…"):
                try:
                    result["references"],note=audit_references(paper,client)
                    result["notes"].append(note)
                except Exception:
                    result.setdefault("incomplete",[]).append("参考文献核查")
                    result["notes"].append("参考文献核查未完成，已保留其他结果。请检查连接后再试。")
    finally:
        if client is not None:
            client.close()
    return result
