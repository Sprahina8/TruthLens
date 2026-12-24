"""Build local MiniLM vectors for public abstracts only. Never index a user draft."""
from hashlib import sha256
import os
from functools import lru_cache
import chinese_journals
import numpy as np

from chinese_journals import inventory,PROVIDER
from install_local_model import ROOT,REVISION
from local_semantic import embed,engine,prepare_draft
from semantic_passages import passages,language

FILE=ROOT/"public-abstracts.npz"


def _signature(records):
    checksum=sha256((REVISION+"-windows-v2").encode())
    for doi in sorted(records):
        checksum.update((doi+"\0"+records[doi][-1]+"\0").encode())
    return checksum.hexdigest()


def documents():
    records,_=inventory()
    keys=[]
    texts=[]
    tokenizer=engine()[0]
    for doi in sorted(records):
        for _,text in passages(records[doi][-1],tokenizer,source=True):
            keys.append(doi)
            texts.append(text)
    return keys,texts,_signature(records)


def _hash(text):
    return sha256((REVISION+"\0"+text).encode()).hexdigest()


def build(reuse=()):
    """Reuse only rows with matching input text and model revision."""
    keys,texts,signature=documents()
    if not keys:
        raise ValueError("请先建立中文期刊索引")
    hashes=[_hash(t) for t in texts]
    positions={}
    for i,h in enumerate(hashes):
        positions.setdefault(h,[]).append(i)
    matrix=np.empty((len(keys),384),dtype=np.float16)
    for path in (FILE,*reuse):
        if not path.exists():
            continue
        with np.load(path,allow_pickle=False) as data:
            if "hashes" not in data:
                continue
            old=data["matrix"]
            for h,v in zip(data["hashes"].astype('U64'),old):
                if h in positions and v.shape==(384,) and np.isfinite(v).all():
                    matrix[positions.pop(h)]=v
    missing=list(positions)
    print(f"{len(keys)} segments, encoding {len(missing)} new unique texts",flush=True)
    for i in range(0,len(missing),512):
        group=missing[i:i+512]
        batch=embed([texts[positions[h][0]] for h in group])
        for h,v in zip(group,batch):
            matrix[positions[h]]=v
        print(f"{min(i+512,len(missing))} / {len(missing)}",flush=True)
    tmp=FILE.with_suffix(".part")
    with tmp.open("wb") as handle:
        np.savez(handle,signature=signature,hashes=np.asarray(hashes,dtype="S64"),matrix=matrix,
                 keys=np.asarray(keys),langs=np.asarray([language(t) for t in texts]))
    os.replace(tmp,FILE)


@lru_cache(maxsize=1)
def _corpus(index_stamp,vector_stamp):
    signature=_signature(inventory()[0])
    with np.load(FILE,allow_pickle=False) as data:
        if signature!=str(data["signature"]):
            raise ValueError("中文期刊语义索引需要重建")
        keys,langs=data["keys"],data["langs"]
        matrix=data["matrix"]
        if len(keys)!=len(langs) or matrix.shape!=(len(keys),384):
            raise ValueError("中文期刊语义索引版本不同")
    return keys,langs,matrix.astype(np.float32)


def semantic_sources(paper,cross=True,include_tail=False,*,cache=None):
    """Score all draft windows. Round-robin chapters before filling by score."""
    from academic_db import Record
    keys,langs,matrix=_corpus(chinese_journals.index_stamp(),FILE.stat().st_mtime_ns)
    targets,_,chapters,vectors,languages=prepare_draft(paper,include_tail,cache)
    if not targets or not len(keys):
        return []
    buckets={}
    groups={lang:np.flatnonzero(langs==lang) for lang in set(langs)}
    for first in range(0,len(targets),32):
        scores=vectors[first:first+32] @ matrix.T
        for k,row in enumerate(scores):
            idx=first+k
            for lang,positions in groups.items():
                different=languages[idx]!=lang
                if different and not cross:
                    continue
                values=row[positions]
                eligible=np.flatnonzero(values>=0.70)
                if not len(eligible):
                    continue
                best=buckets.setdefault((chapters[idx],different),{})
                for j in eligible[np.argsort(-values[eligible],kind="stable")[:16]]:
                    doi=str(keys[positions[j]])
                    best[doi]=max(best.get(doi,0),float(values[j]))
    queues=[sorted(d,key=d.get,reverse=True) for d in buckets.values()]
    rows,_=inventory()
    found={}
    # When there are many chapters spread the first choices through the draft.
    if len(queues)>24:
        firsts=set(np.linspace(0,len(queues)-1,24,dtype=int))
        queues=[q for i,q in enumerate(queues) if i in firsts]+[q for i,q in enumerate(queues) if i not in firsts]
    while queues and len(found)<24:
        for q in queues:
            while q and q[0] in found:
                q.pop(0)
            if q and len(found)<24:
                doi=q.pop(0)
                journal,year,issue,title,abstract=rows[doi]
                found[doi]=Record(PROVIDER,doi,chinese_journals.article_label(journal,year,issue,title),
                                  "https://doi.org/"+doi,abstract,doi)
        queues=[q for q in queues if q]
    return list(found.values())


if __name__=="__main__":
    build()
