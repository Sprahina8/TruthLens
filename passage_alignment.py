"""Align changed Chinese passages against unmodified source offsets."""
from collections import Counter, defaultdict
import re

from paper_sections import regions
from paper_match import normalize
from plagiarism_skill import trigrams, fuzzy_score, FUZZY_THRESHOLD

HAN = re.compile(r"[\u3400-\u9fff]")
LINE = re.compile(r"[^\r\n]+")
SENTENCE = re.compile(r"[^。！？!?；;\r\n]+[。！？!?；;]*")


def bridges(text, include_tail=False):
    """Adjacent short units across a wrap. Never stitch separate chapters or cells."""
    for left,right in regions(text,include_tail):
        previous = None
        short_start = None
        for line in LINE.finditer(text,left,right):
            if not line[0].strip():
                continue
            pieces = list(SENTENCE.finditer(text,line.start(),line.end()))
            if not pieces:
                previous = None
                short_start = None
                continue
            first = pieces[0]
            if previous is not None:
                a,b = previous.start(),first.end()
                before,after = previous[0].strip(),first[0].strip()
                if before and after and before!=after and HAN.search(before) and HAN.search(after):
                    # Keep complete standalone sentences independent. A broken short
                    # line, on the other hand, can become meaningful with its neighbour.
                    separated = text[previous.end():first.start()].count("\n")>1
                    if before[-1] not in "。！？!?；;" or min(len(before),len(after))<12 or separated:
                        a = max(short_start if short_start is not None else a,first.start()-68)
                        b = min(b,first.start()+68)
                        raw = text[a:b]
                        if len(raw)<=180 and sum(c.isalnum() for c in raw)>=12:
                            yield a+len(raw)-len(raw.lstrip()),raw.strip()
            if len(pieces)==1 and len(first[0])<12 and HAN.search(first[0]):
                if short_start is None or first.end()-short_start>=52:
                    short_start = first.start()
            else:
                short_start = None
            previous = pieces[-1]


class Alignment:
    """Use votes for the relative offset of shared anchors, then verify actual text."""
    def __init__(self, values):
        self.anchors = defaultdict(list)
        self.targets = {}
        for i,value in enumerate(values):
            if not (20<=len(value)<=500 and HAN.search(value)):
                continue
            unique = {value[k:k+4]:k for k in range(len(value)-3)}
            if len(unique)<6:
                continue
            self.targets[i] = value
            for key,k in unique.items():
                bucket = self.anchors[key]
                if len(bucket)<=32:
                    bucket.append((i,k))

    def matches(self, source):
        if not self.targets:
            return
        for left,right in regions(source):
            value,offsets = normalize(source[left:right])
            votes = defaultdict(Counter)
            seen = Counter()
            for j in range(len(value)-3):
                key = value[j:j+4]
                anchors = self.anchors.get(key)
                if not anchors or len(anchors)>32 or seen[key]>=32:
                    continue
                seen[key]+=1
                for i,k in anchors:
                    votes[i][j-k]+=1
            for i,counts in votes.items():
                target = self.targets[i]
                if sum(counts.values())<4:
                    continue
                target_grams = trigrams(target)
                for delta,n in counts.most_common(2):
                    if n<3:
                        continue
                    a,b = max(0,delta),min(len(value),delta+len(target))
                    if b-a<max(16,len(target)*.70):
                        continue
                    other = value[a:b]
                    if other in target or target in other:
                        # Do not turn an exact alignment into a shifted near match.
                        break
                    score = fuzzy_score(target_grams,trigrams(other))
                    if score>=FUZZY_THRESHOLD:
                        start,end = left+offsets[a],left+offsets[b-1]+1
                        if end-start<=max(256,len(target)*3):
                            yield i,start,source[start:end],score
                        break
