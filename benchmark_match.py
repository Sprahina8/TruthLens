"""Reproduce the phase 15 local-only comparison benchmark from the app directory."""
import gzip
import json
import random
import statistics
import time
from pathlib import Path

from integrity_review import review
from paper_match import compare_passages

rng = random.Random(1234)


def text(n):
    return ''.join(chr(19968+rng.randrange(1300)) for _ in range(n))


def paper(n):
    return "".join(text(49)+"。" for _ in range(n//50))


def run(title, manuscript, sources, loops=3):
    exact, fuzzy, combined = [], [], []
    for _ in range(loops):
        start = time.perf_counter()
        (hits,total,rows),mask,counts = compare_passages(manuscript,sources,detailed=True)
        halfway = time.perf_counter()
        pairs = review(manuscript,sources)[0]
        end = time.perf_counter()
        exact.append(halfway-start)
        fuzzy.append(end-halfway)
        combined.append(end-start)
        assert hits == sum(mask) and max(counts) <= hits
    print(title, len(manuscript), len(sources), "hits", hits, total,
          "segments", sum(n for _,n,_ in rows), "fuzzy", len(pairs),
          f"exact {statistics.median(exact):.4f}s fuzzy {statistics.median(fuzzy):.4f}s "
          f"sum {statistics.median(combined):.4f}s", flush=True)


if __name__ == "__main__":
    for n,k in [(500,5),(20000,40),(100000,80)]:
        p=paper(n)
        sources=[(str(i),paper(800)+p[i*45:i*45+32]+paper(700)) for i in range(k)]
        run("synthetic",p,sources)
    docs=[]
    for batch in sorted(Path(".chinese-text").glob("s13-*.json.gz")):
        docs.extend(json.loads(gzip.decompress(batch.read_bytes())))
        if len(docs)>=80:
            docs=docs[:80]
            break
    if len(docs)==80:
        p="\n".join(r["body"][:1700] for r in docs[::6])
        run("library",p,[(r["title"],r["body"]) for r in docs])
