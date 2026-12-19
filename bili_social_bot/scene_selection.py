"""Spend an existing vision budget on both sides of visible changes."""
from functools import lru_cache
from pathlib import Path
import re


def is_frame(path):
    return bool(re.search(r'(?:^|/)frames/frame_[^/]+\.jpg$',str(path).replace('\\','/'),re.I))


@lru_cache(maxsize=160)
def _thumbnail(filename, mtime, size):
    from PIL import Image
    with Image.open(filename) as image:
        image.draft('RGB',(48,32))
        return image.resize((32,18)).convert('RGB').tobytes()


def _changes(paths):
    previous=None
    scores=[]
    for index,filename in enumerate(paths):
        try:
            stat=Path(filename).stat()
            current=_thumbnail(str(filename),stat.st_mtime_ns,stat.st_size)
        except (ImportError,OSError,ValueError):
            previous=None
            continue
        if previous is not None:
            # A caption or hand movement may change just one sixth of a row.
            # Compare small horizontal strips as well as the whole frame.
            diff=bytes(abs(a-b) for a,b in zip(previous,current))
            delta=sum(diff)/len(diff)
            peak=max(sum(diff[i:i+24]) for i in range(0,len(diff),24))/24
            if delta>=9 or (delta>=1.2 and peak>=55):
                scores.append((delta+peak*.16,index))
        previous=current
    return sorted(scores,reverse=True)


def highlights(paths,limit):
    """Reserve timeline anchors, then adjacent pairs. A cut is a candidate, not a plot claim."""
    paths=list(dict.fromkeys(paths))
    n=len(paths)
    if limit<=0:return []
    if n<=limit:return paths
    if limit==1:return [paths[n//2]]
    chosen={0,n-1}
    if limit>=5:chosen.add(n//2)
    # Bound CPU even when importing a very large legacy cache.
    if limit>=3 and n<=120:
        budget=max(1,limit//2)
        selected_cuts=[]
        changes=_changes(paths)
        # Spend the first pass across different moments. Fast flashes should
        # not consume all pairs before another scene gets a chance.
        spread=max(2,n//(2*limit))
        ordered=[]
        later=[]
        for score,index in changes:
            if any(abs(index-cut)<spread for cut in selected_cuts):
                later.append(index)
            else:
                selected_cuts.append(index)
                ordered.append(index)
        for index in ordered+later:
            pair={index-1,index}-chosen
            if not pair:continue
            if len(pair)>min(budget,limit-len(chosen)):
                if limit==3 and index not in chosen:pair={index}
                else:continue
            chosen.update(pair)
            budget-=len(pair)
            if not budget or len(chosen)==limit:break
    # Fill the largest uncovered gaps in order, keeping chronological output.
    while len(chosen)<limit:
        order=sorted(chosen)
        left,right=max(zip(order,order[1:]),key=lambda p:p[1]-p[0])
        chosen.add((left+right)//2)
    return [paths[i] for i in sorted(chosen)]


def covered(inputs,boards):
    return {p for path in inputs for p in boards.get(path,(path,)) if is_frame(p)}


def chronological(inputs,frames,boards):
    """Boards are stored before details. Do not mistake that storage order for time."""
    index={p:i for i,p in enumerate(frames) if is_frame(p)}
    def position(path):
        times=[index[p] for p in boards.get(path,(path,)) if p in index]
        return (sum(times)/len(times)) if times else -1
    return sorted(inputs,key=position)
