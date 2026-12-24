"""Offline CPU sentence embeddings. Model artifacts are never downloaded at runtime."""
from functools import lru_cache
from collections import OrderedDict
import hashlib
from pathlib import Path
import sys
import threading
import numpy as np

from install_local_model import MODEL_DIR, FILES, ROOT
from paper_match import normalize
from passage_alignment import Alignment
from academic_phrases import common_kind, common_evidence
from plagiarism_skill import fuzzy_score,trigrams
from semantic_passages import passages,chapter_map,language,direction,conflicts,trend,neutral_claim

LOCK=threading.Lock()
MIN_SCORE=0.78


def installed():
    return all((MODEL_DIR/Path(name).name).is_file() for name in FILES)


@lru_cache(maxsize=1)
def engine():
    packages=str(ROOT/"packages")
    if packages not in sys.path:
        sys.path.append(packages)
    import onnxruntime as ort
    from tokenizers import Tokenizer
    for filename,digest in FILES.items():
        path=MODEL_DIR/Path(filename).name
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=digest:
                raise ValueError("本地模型校验失败")
    tokenizer=Tokenizer.from_file(str(MODEL_DIR/"tokenizer.json"))
    tokenizer.enable_truncation(max_length=128)
    tokenizer.enable_padding(pad_id=tokenizer.token_to_id("<pad>"),pad_token="<pad>")
    options=ort.SessionOptions()
    options.intra_op_num_threads=3
    options.inter_op_num_threads=1
    options.add_session_config_entry("session.intra_op.allow_spinning","0")
    session=ort.InferenceSession(str(MODEL_DIR/"model_quint8_avx2.onnx"),
                                 sess_options=options,providers=["CPUExecutionProvider"])
    return tokenizer,session


def embed(values,progress=None):
    # Keep the inference lock per batch so a long draft cannot monopolize it.
    tokenizer,model=engine()
    batches=[]
    order=sorted(range(len(values)),key=lambda i:len(values[i]))
    for start in range(0,len(values),16):
        with LOCK:
            tokens=tokenizer.encode_batch([values[i] for i in order[start:start+16]])
            ids=np.array([t.ids for t in tokens],dtype=np.int64)
            mask=np.array([t.attention_mask for t in tokens],dtype=np.int64)
            states=model.run(None,{"input_ids":ids,"attention_mask":mask,
                                   "token_type_ids":np.zeros_like(ids)})[0]
            active=mask[:,:,None].astype(np.float32)
            vecs=(states*active).sum(axis=1)/active.sum(axis=1)
            batches.append(vecs/np.maximum(np.linalg.norm(vecs,axis=1,keepdims=True),1e-8))
        if progress:
            progress(min(start+16,len(values)),len(values))
    return np.vstack(batches)[np.argsort(order)]


def _unique_vectors(texts,progress=None):
    unique=list(dict.fromkeys(texts))
    values=embed(unique,progress) if progress else embed(unique)
    if len(unique)==len(texts):
        return values
    indices={s:i for i,s in enumerate(unique)}
    return values[[indices[s] for s in texts]]


class ReferenceMemo:
    """One tab, bounded source vectors only. Never store raw text or draft vectors."""
    def __init__(self,limit=24*1024*1024):
        self.limit=limit
        self.size=0
        self.items=OrderedDict()

    def vectors(self,texts,stats):
        # Quantized inference can depend on batch composition. Only reuse an
        # identical ordered input, including duplicate positions and boundaries.
        h=hashlib.sha256()
        for text in texts:
            data=text.encode("utf-8")
            h.update(len(data).to_bytes(4,"little"))
            h.update(data)
        key=h.digest()
        if key in self.items:
            self.items.move_to_end(key)
            stats["reused"]+=len(texts)
            return self.items[key]
        values=_unique_vectors(texts)
        if values.nbytes<=self.limit:
            while self.size+values.nbytes>self.limit:
                self.size-=self.items.popitem(last=False)[1].nbytes
            self.items[key]=values
            self.size+=values.nbytes
        return values


def prepare_draft(paper,include_tail=False,cache=None):
    """Share one draft encoding between retrieval and verification within one run."""
    if cache is not None and cache.get("paper")==paper and cache.get("tail")==include_tail:
        return cache["draft"]
    targets=list(passages(paper,engine()[0],include_tail))
    chapters,indices=chapter_map(paper,targets,include_tail)
    texts=[s for _,s in targets]
    notify=cache.get("on_draft") if cache is not None else None
    vectors=_unique_vectors(texts,notify) if texts else np.empty((0,384),dtype=np.float32)
    draft=targets,chapters,indices,vectors,[language(s) for s in texts]
    if cache is not None:
        cache.update(paper=paper,tail=include_tail,draft=draft)
    return draft


def _reference_batches(sources,tokenizer,norms):
    block=[]
    alignment=Alignment(norms)
    for index,(name,body) in enumerate(sources):
        seen=set()
        for pos,text in passages(body,tokenizer,source=True):
            seen.add((pos,normalize(text)[0]))
            block.append((index,name,pos,text))
            if len(block)==384:
                yield block
                block=[]
        for _,pos,text,_ in alignment.matches(body):
            key = pos,normalize(text)[0]
            if key in seen or tokenizer.encode(text).overflowing:
                continue
            seen.add(key)
            block.append((index,name,pos,text))
            if len(block)==384:
                yield block
                block=[]
    if block:
        yield block


def _trend_vectors(texts,langs,needed=None,encode=_unique_vectors):
    groups={}
    for i,text in enumerate(texts):
        sign=trend(text)
        if sign and langs[i] in ("中文","英文") and (needed is None or (langs[i],sign) in needed):
            groups.setdefault((langs[i],sign),[]).append(i)
    return {key:(indices,encode([neutral_claim(texts[i],key[1]) for i in indices]))
            for key,indices in groups.items()}


def _opposite_claims(draft,refs,ref_vec,ref_lang,best,neutral,encode):
    """Only flag reversed directions. Never use altered text as evidence."""
    targets,chapters,indices,vectors,langs=draft
    if not neutral:
        return
    needed={("中文" if lang=="英文" else "英文",-sign) for lang,sign in neutral}
    sources=_trend_vectors([r[-1] for r in refs],ref_lang,needed,encode)
    for (lang,sign),(positions,values) in neutral.items():
        partner=("中文" if lang=="英文" else "英文",-sign)
        if partner not in sources:
            continue
        cols,right=sources[partner]
        for a in range(0,len(positions),96):
            matrix=values[a:a+96] @ right.T
            for r,c in zip(*np.where(matrix>=0.82)):
                i,j=positions[a+r],cols[c]
                start,text=targets[i]
                _,name,ref_start,other=refs[j]
                raw=float(vectors[i] @ ref_vec[j])
                if raw<0.45 or raw>=0.65 or best[i].get("表述冲突待核",{}).get("score",-1)>=raw:
                    continue
                if conflicts(text,other)!="变化方向相反":
                    continue
                best[i]["表述冲突待核"]=dict(start=start,original=text,source=name,reference=other,
                    reference_start=ref_start,score=raw,label="表述冲突待核",engine="本地 MiniLM",
                    reason="变化方向相反。将方向词换成中性表达后，两句其余内容相近，请核对研究对象和增减方向。",
                    chapter=chapters[indices[i]]["title"],chapter_index=indices[i],
                    direction=direction(langs[i],ref_lang[j]))


def _score_batch(draft,refs,best,cross,norms,neutral,memo=None,usage=None):
    targets,chapters,indices,vectors,langs=draft
    ref_text=[r[-1] for r in refs]
    ref_vec=memo.vectors(ref_text,usage) if memo is not None else _unique_vectors(ref_text)
    # Equal source text yields identical evidence. Stable tie-breaking always
    # chooses its first occurrence within this batch.
    firsts={}
    for j,text in enumerate(ref_text):
        firsts.setdefault(text,j)
    if len(firsts)<len(refs):
        refs=[refs[j] for j in firsts.values()]
        ref_vec=ref_vec[list(firsts.values())]
        ref_text=list(firsts)
    ref_norm=[normalize(t)[0] for t in ref_text]
    ref_lang=[language(t) for t in ref_text]
    def encode(texts):
        return memo.vectors(texts,{"reused":0}) if memo is not None else _unique_vectors(texts)
    _opposite_claims(draft,refs,ref_vec,ref_lang,best,neutral,encode)
    for first in range(0,len(targets),96):
        # The working similarity matrix is at most 96 by 384, regardless of
        # the manuscript length. Every batch is compared, including the last.
        matrix=vectors[first:first+96] @ ref_vec.T
        for row,scores in enumerate(matrix):
            i=first+row
            if scores.max()<0.65:
                continue
            start,text=targets[i]
            eligible=np.flatnonzero(scores>=0.65)
            for j in eligible[np.argsort(-scores[eligible],kind="stable")]:
                different=langs[i]!=ref_lang[j]
                if (different and not cross) or norms[i]==ref_norm[j]:
                    continue
                if not different and (norms[i] in ref_norm[j] or ref_norm[j] in norms[i]):
                    continue
                score=float(scores[j])
                label="跨语言重合" if different else "近义改写"
                # Keep a conflict independently: it must not displace a genuine
                # translation or be displayed as a supporting paraphrase.
                if all(best[i].get(k,{}).get("score",-1)>=score for k in (label,"表述冲突待核")):
                    continue
                _,name,ref_start,other=refs[j]
                issue=conflicts(text,other)
                if score<MIN_SCORE:
                    if not issue:
                        continue
                    if not different and fuzzy_score(trigrams(norms[i]),trigrams(ref_norm[j]))<0.25:
                        continue
                reason="本地多语言模型选出的相似句，请核对上下文和引用。"
                if issue:
                    label="表述冲突待核"
                    reason=issue+"，请核对是否表达了不同结论。该项不作为改写或翻译命中。"
                if best[i].get(label,{}).get("score",-1)>=score:
                    continue
                best[i][label]=dict(start=start,original=text,source=name,reference=other,
                    reference_start=ref_start,score=score,label=label,reason=reason,engine="本地 MiniLM",
                    chapter=chapters[indices[i]]["title"],chapter_index=indices[i],
                    direction=direction(langs[i],ref_lang[j]))


def distinct_evidence(candidates):
    """Suppress contained snippets only when both document coordinates overlap."""
    groups = {}
    for row in sorted(candidates,key=lambda r:(-len(r["original"]),-r["score"])):
        key = (row["source"],row["label"])
        positions = groups.setdefault(key,{})
        a,b = row["start"],row["reference_start"]
        end = a+len(row["original"])
        nested = False
        for prev in positions.get(a//128,()):
            start,ref = prev["start"],prev["reference_start"]
            if start<=a and end<=start+len(prev["original"]):
                overlap = min(b+len(row["reference"]),ref+len(prev["reference"]))-max(b,ref)
                if overlap>=.7*min(len(row["reference"]),len(prev["reference"])):
                    nested = True
                    break
        if not nested:
            for k in range(a//128,(end-1)//128+1):
                positions.setdefault(k,[]).append(row)
            yield row


def local_review(paper,sources,cross=True,include_tail=False,*,cache=None,stats=None,progress=None):
    draft=prepare_draft(paper,include_tail,cache)
    targets,chapters,indices,_,_=draft
    if not targets:
        return [],"本地语义复核未执行，正文中没有达到 12 个有效字符的可比段落。"
    norms=[normalize(s)[0] for _,s in targets]
    # Score equal draft passages once. Keep all original anchors for alignment,
    # then restore positions and chapters before suppressing nested evidence.
    lookup={}
    representatives=[]
    for i,(_,text) in enumerate(targets):
        if text not in lookup:
            lookup[text]=len(representatives)
            representatives.append(i)
    reduced=len(representatives)<len(targets)
    scoring=draft
    if reduced:
        scoring=([targets[i] for i in representatives],chapters,[indices[i] for i in representatives],
                 draft[3][representatives],[draft[4][i] for i in representatives])
    best=[{} for _ in representatives]
    normalized=[norms[i] for i in representatives]
    neutral=_trend_vectors(list(lookup),scoring[4]) if cross else {}
    memo=cache.get("reference_memo") if cache else None
    usage={"reused":0}
    count=0
    used=set()
    for refs in _reference_batches(sources,engine()[0],norms):
        _score_batch(scoring,refs,best,cross,normalized,neutral,memo,usage)
        count+=len(refs)
        used.update(r[0] for r in refs)
        if progress:
            progress(len(targets),count,refs[-1][0]+1,len(sources))
    if not count:
        return [],"本地语义复核未执行，来源中没有达到 12 个有效字符的可比段落。"
    common=[]
    remaining=[]
    for i,(start,text) in enumerate(targets):
        for row in best[lookup[text]].values():
            if reduced:
                row=dict(row,start=start,chapter_index=indices[i],chapter=chapters[indices[i]]["title"])
            kind = common_kind(row["original"])
            if kind and row["label"]!="表述冲突待核":
                common.append(common_evidence(kind,"本地语义",row["start"],row["original"],row["source"],
                                              row["reference"],row["score"],row["reference_start"]))
            else:
                remaining.append(row)
    candidates=list(distinct_evidence(remaining))
    candidates.sort(key=lambda r:(-r["score"],r["start"]))
    covered=sum(row["covered"] for row in chapters)
    total=sum(row["total"] for row in chapters)
    if stats is not None:
        stats.update(segments=len(targets),covered=covered,total=total,chapters=chapters,common=common,
                    sources=len(used),source_total=len(sources),references=count,cross=cross,
                    reused=usage["reused"],distinct_segments=len(representatives))
    note=(f"本地 MiniLM · 已逐段比对正文 {len(targets):,} 个片段，覆盖 {covered:,}/{total:,} 个有效字符。"
          f"来源 {len(used)}/{len(sources)} 份，共 {count:,} 个片段。"
          "相邻中文短行和断句会合并复核，合并后不足 12 个有效字符的片段不参与。"
          +("已开启跨语言识别。" if cross else "只比较同语言片段。")
          +f"相似候选阈值 {MIN_SCORE:.2f}。增减方向、数字等冲突单独核对。每个正文片段每类保留最相近的一项，合并同源重叠提示，不计入逐字重复率。")
    return candidates,note
