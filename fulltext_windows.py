"""Local Chinese passage retrieval. Only verified public records enter the on-disk index."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import os
import tempfile
import threading

import numpy as np

import chinese_fulltext as ft
from paper_match import normalize
from paper_sections import regions
from plagiarism_skill import FUZZY_THRESHOLD, fuzzy_score, trigrams

WIDTH, STEP, DIM = 112, 72, 96
BUCKETS = 1 << 19
VERSION = f"ri-2-{WIDTH}-{STEP}-{DIM}-{BUCKETS}"
LOCK = threading.Lock()


def bigrams(value):
    code = np.frombuffer(value.encode("utf-32-le"), dtype="<u4")
    # Hash collisions affect retrieval only. Evidence is checked against the original text.
    return (code[:-1]*1000003 + code[1:]) & (BUCKETS-1)


def signature(rows):
    digest = sha256(VERSION.encode())
    for row in rows:
        digest.update(row["sha256"].encode())
    return digest.hexdigest()


def unit(matrix):
    return matrix / np.maximum(np.linalg.norm(matrix,axis=-1,keepdims=True),1e-8)


def build(rows, progress=None):
    """Random indexing: a term is represented by the contexts in which it occurs.
    Pool those vectors per overlapping passage, retaining a separate lexical posting list.
    """
    rng = np.random.default_rng(1701)
    contexts = rng.standard_normal((len(rows),DIM),dtype=np.float32)
    terms = np.zeros((BUCKETS,DIM),np.float32)
    frequency = np.zeros(BUCKETS,np.int32)
    blocks,spans,words = [],[],[]
    for i,row in enumerate(rows):
        text = row["body"]
        doc = []
        for a,b in regions(text):
            value,offset = normalize(text[a:b])
            if len(value)<12:
                continue
            codes = bigrams(value)
            doc.append(codes)
            starts = list(range(0,max(1,len(value)-WIDTH+1),STEP))
            if starts[-1]+WIDTH < len(value):
                starts.append(len(value)-WIDTH)
            for left in starts:
                right = min(len(value),left+WIDTH)
                ids = np.unique(codes[left:right-1])
                spans.append((i,a+offset[left],a+offset[right-1]+1))
                words.append(len(ids))
                blocks.append(ids)
        if doc:
            ids = np.unique(np.concatenate(doc))
            frequency[ids] += 1
            terms[ids] += contexts[i]
        if progress and (i+1)%500==0:
            progress(i+1,len(rows))
    # Center the projection so corpus-wide boilerplate is not a semantic direction.
    if len(rows):
        terms -= frequency[:,None].astype(np.float32)*contexts.mean(axis=0)
    idf = np.log((len(rows)+1)/(frequency.astype(np.float32)+1))+1
    idf[frequency==0] = 0
    terms = unit(terms)*idf[:,None]
    # Singleton terms cannot express shared context. They still contribute lexical evidence.
    terms[frequency<2] = 0
    matrix = np.zeros((len(blocks),DIM),np.float32)
    for i in range(0,len(blocks),2048):
        group = blocks[i:i+2048]
        offsets = np.cumsum([0]+words[i:i+len(group)-1])
        matrix[i:i+len(group)] = unit(np.add.reduceat(terms[np.concatenate(group)],offsets,axis=0))
    if progress:
        progress(len(rows),len(rows))
    # Drop ubiquitous postings to bound work on long manuscripts.
    flat = np.concatenate(blocks) if blocks else np.empty(0,np.uint32)
    del blocks
    ids = np.repeat(np.arange(len(spans),dtype=np.int32),words)
    counts = np.bincount(flat,minlength=BUCKETS)
    keep = counts[flat]<=max(48,len(spans)//150)
    flat,ids = flat[keep],ids[keep]
    pointers = np.cumsum(np.r_[0,np.bincount(flat,minlength=BUCKETS)],dtype=np.int64)
    return dict(spans=np.asarray(spans,dtype=np.int32).reshape(-1,3),
                terms=terms.astype(np.float16),idf=idf,matrix=matrix.astype(np.float16),
                postings=ids[flat.argsort()],pointers=pointers)


def save(rows, path, progress=None):
    data = build(rows,progress)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix=".part") as handle:
        temp = Path(handle.name)
        try:
            np.savez(handle,signature=signature(rows),**data)
            handle.close()
            os.replace(temp,path)
        finally:
            temp.unlink(missing_ok=True)
    return len(data["spans"])


@lru_cache(maxsize=1)
def _load(files, path, stamp):
    rows = ft._load(files)[0]
    if not rows:
        return rows,None
    if not stamp:
        if sum(len(r["body"]) for r in rows)>1_000_000:
            raise ValueError("全文片段索引尚未生成")
        return rows,build(rows)
    with np.load(path,allow_pickle=False) as data:
        if data["signature"].item()!=signature(rows):
            raise ValueError("全文已更新，需要重建片段索引")
        index = {k:data[k] for k in ("spans","postings","pointers","matrix","terms","idf")}
    n = len(index["spans"])
    if (index["spans"].shape!=(n,3) or index["matrix"].shape!=(n,DIM)
            or index["terms"].shape!=(BUCKETS,DIM) or index["idf"].shape!=(BUCKETS,)
            or index["pointers"].shape!=(BUCKETS+1,) or index["pointers"][-1]!=len(index["postings"])):
        raise ValueError("片段索引不完整")
    index["matrix"] = index["matrix"].astype(np.float32)
    return rows,index


def corpus():
    with LOCK:
        path = ft.ROOT/"windows.npz"
        return _load(ft.stamp(),path,path.stat().st_mtime_ns if path.exists() else 0)


def lexical(index, ids):
    """IDF-weighted query coverage, counting a repeated phrase only once."""
    pointers = index["pointers"]
    a,b = pointers[ids],pointers[ids+1]
    lengths = b-a
    if not lengths.sum():
        return []
    locations = np.repeat(a-np.cumsum(lengths)+lengths,lengths)+np.arange(lengths.sum())
    posting = index["postings"][locations]
    doc,inverse = np.unique(posting,return_inverse=True)
    weights = index["idf"][ids]
    counts = np.bincount(inverse.ravel(), weights=np.repeat(weights,lengths))
    totals = counts / max(float(weights.sum()),1)
    top = np.argsort(-totals,kind="stable")[:8]
    return [(int(doc[i]),float(totals[i])) for i in top if totals[i]>=.065 and counts[i]>=9]


def shortlist(index, targets, languages):
    # Sparse matching covers every distinct Chinese window. Bound dense search
    # independently and sample through the end, never just a leading prefix.
    queries = {}
    for i,(_,raw) in enumerate(targets):
        if languages[i]=="中文" or any("\u3400"<=c<="\u9fff" for c in raw):
            value = normalize(raw)[0]
            if len(value)>=12:
                queries.setdefault(value,i)
    same = {}
    dense = []
    choices = set(np.linspace(0,len(queries)-1,min(len(queries),96),dtype=int))
    for n,(value,i) in enumerate(queries.items()):
        ids = np.unique(bigrams(value))
        hits = lexical(index,ids)
        for pos,score in hits:
            same[i,pos] = (score,0.)
        if n in choices:
            vec = index["terms"][ids].astype(np.float32).sum(axis=0)
            if vec.any():
                dense.append((i,unit(vec)))
    matrix = index["matrix"]
    for start in range(0,len(dense),16):
        group = dense[start:start+16]
        vectors = np.stack([v for _,v in group])
        for base in range(0,len(matrix),65536):
            scores = vectors @ matrix[base:base+65536].T
            for (i,_),line in zip(group,scores):
                top = np.argpartition(-line,min(3,len(line)-1))[:3]
                for j in top:
                    if line[j]>.40:
                        key = (i,base+int(j))
                        same[key] = (same.get(key,(0.,0.))[0],float(line[j]))
    return same


def balanced(items, chapters, limit):
    """Reserve slots for different chapters and keep distinct sources."""
    buckets = {}
    for score,i,doc,pos in sorted(items,reverse=True):
        buckets.setdefault(chapters[i],{}).setdefault(doc,(score,i,doc,pos))
    ordered = [list(group.values()) for group in buckets.values()]
    seen = set()
    while ordered:
        for group in ordered:
            while group and group[0][2] in seen:
                group.pop(0)
            if group:
                item = group.pop(0)
                yield item
                seen.add(item[2])
                if len(seen)>=limit:
                    return
        ordered = [g for g in ordered if g]


def semantic_fulltexts(paper,include_tail=False,*,cache=None,exclude=()):
    from local_semantic import prepare_draft, embed
    rows,index = corpus()
    if index is None or not len(index["spans"]):
        return [],"本机暂无可检索的中文全文片段。"
    targets,_,chapters,vectors,langs = prepare_draft(paper,include_tail,cache)
    spans = index["spans"]
    scores = shortlist(index,targets,langs)
    choices = [(lex+.28*context,i,int(spans[pos,0]),pos)
               for (i,pos),(lex,context) in scores.items()
               if rows[spans[pos,0]]["url"] not in exclude]
    primary = list(balanced(choices,chapters,min(64,8+len(targets)*2)))
    # Different windows of one work may win on context and on exact phrases.
    # Verify both before deduplicating the work, especially at chapter boundaries.
    pool = list(primary)
    strongest = {}
    for item in choices:
        _,i,d,p = item
        if d not in strongest or scores[i,p][0] > strongest[d][0]:
            strongest[d] = scores[i,p][0],item
    for item in primary:
        lex,other = strongest[item[2]]
        if lex>0 and other!=item:
            pool.append(other)
    verified = []
    if pool:
        snippets = [rows[d]["body"][spans[p,1]:spans[p,2]] for _,_,d,p in pool]
        for (score,i,d,p),vec,raw in zip(pool,embed(snippets),snippets):
            similarity = float(vectors[i] @ vec)
            # Admission for full comparison is not a finding or a plagiarism rate.
            lex = scores[i,p][0]
            # Mixed tables and technical terms can lose their most common bigrams
            # in the posting filter. Check actual trigrams without hashing or IDF.
            grams = trigrams(normalize(targets[i][1])[0])
            overlap = fuzzy_score(grams,trigrams(normalize(raw)[0])) if len(grams)>=18 else 0.
            if lex>=.23 or similarity>=.70 or (lex>=.09 and similarity>=.53) or overlap>=FUZZY_THRESHOLD:
                verified.append((score+max(similarity,overlap),i,d,p))
    selected = [ft.record(rows[d]) for _,_,d,_ in balanced(verified,chapters,8)]
    note = (f"中文全文片段检索 · {len(rows):,} 篇，{len(spans):,} 个重叠片段。"
            f"短词组和上下文向量初筛，MiniLM 复排 {len(primary)} 篇的 {len(pool)} 个片段，补选 {len(selected)} 篇全文（最多 8 篇）。"
            "上下文向量最多抽取 96 个不同的含汉字片段，短词组检索覆盖全部可比含汉字片段。入选不代表重复。")
    return selected,note


if __name__=="__main__":
    records = ft.inventory()[0]
    print("public documents",len(records),flush=True)
    count = save(records,ft.ROOT/"windows.npz",lambda n,total:print(n,total,flush=True))
    print("indexed passages",count,flush=True)
