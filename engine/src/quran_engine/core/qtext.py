"""Quran text utilities: normalization, word stream index."""
import json,re,unicodedata
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
Q=json.load(open(_ENGINE_ROOT+'/data/quran.json'))
def strip_marks(s):
    return ''.join(c for c in s if unicodedata.category(c) not in ('Mn','Me','Cf') and c not in 'ـ')
def skel(s):
    """consonantal skeleton: removes diacritics/hamza seats/alefs so Uthmani and simple spelling compare equal"""
    s=s.replace('وٰ','').replace('ؤٰ','')
    out=[]
    n=sum(1 for c in s if unicodedata.category(c) not in ('Mn','Me','Cf') and c!='ـ'); bi=-1
    for c in s:
        if unicodedata.category(c) in ('Mn','Me','Cf') or c=='ـ': continue
        bi+=1
        if c in 'اأإآٱءٰ': continue
        if c=='ى' and bi<n-1: continue
        c={'ؤ':'و','ئ':'ي','ى':'ي','ة':'ه'}.get(c,c)
        if 'ء'<=c<='ي': out.append(c)
    return ''.join(out)
_SKEL_DROP=('\u0648\u0670','\u0648\u0654\u0670')          # the two sequences that skel() deletes before it reads the letters
def skel_idx(s):
    """skel(s) with, for every skeleton letter, the index of its character in `s` (the same rules as skel, checked against it over every Quran word and random strings; used to put a skeleton range back onto the characters, and so the frames, of a recognized word)"""
    idx=list(range(len(s))); t=s
    for pat in _SKEL_DROP:
        cut=[m.start() for m in re.finditer(re.escape(pat),t)]
        if cut:
            gone={j+k for j in cut for k in range(len(pat))}; idx=[i for q,i in enumerate(idx) if q not in gone]; t=''.join(c for q,c in enumerate(t) if q not in gone)
    n=sum(1 for c in t if unicodedata.category(c) not in ('Mn','Me','Cf') and c!='ـ'); bi=-1; out=[]
    for j,c in enumerate(t):
        if unicodedata.category(c) in ('Mn','Me','Cf') or c=='ـ': continue
        bi+=1
        if c in 'اأإآٱءٰ': continue
        if c=='ى' and bi<n-1: continue
        c={'ؤ':'و','ئ':'ي','ى':'ي','ة':'ه'}.get(c,c)
        if 'ء'<=c<='ي': out.append((c,idx[j]))
    return ''.join(c for c,_ in out),[i for _,i in out]
# global word stream
WORDS=[]   # (surah,ayah,wordidx)
SK=[]      # skeleton per word
VERSE_START={}  # (s,a)->global index of first word
for s in range(1,115):
    for v in Q[str(s)]['verses']:
        VERSE_START[(s,v['ayah'])]=len(WORDS)
        for w in v['words']:
            WORDS.append((s,v['ayah'],w['i'])); SK.append(skel(w['u']))
def gidx(s,a,w): return VERSE_START[(s,a)]+w-1

# pseudo-verses for non-Quranic formulae (ids continue after the Quran): istiadha = surah -1, basmala = surah 0
FORMULA_TEXT={'istiadha':['أَعُوذُ','بِٱللَّهِ','مِنَ','ٱلشَّيْطَـٰنِ','ٱلرَّجِيمِ'],'basmala':['بِسْمِ','ٱللَّهِ','ٱلرَّحْمَـٰنِ','ٱلرَّحِيمِ']}
FORMULA_SURAH={'istiadha':-1,'basmala':0}

for _n,_ws in FORMULA_TEXT.items():
    for _i,_w in enumerate(_ws,1): WORDS.append((FORMULA_SURAH[_n],1,_i)); SK.append(skel(_w))
