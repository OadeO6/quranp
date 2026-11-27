"""Arabic MORPHOLOGY of every word of the engine data, as 'atoms' (data/morph/atoms.json, built from data/morph/quran-morphology.txt).

WHY.  The lexicon of tools/sahih_split2.py treated an Arabic word as ONE unit.  An Arabic word is several: 'wa-mimman' = and + from + whom, 'ala-hi' = on + him, 'ya'kulu-na' = they + eat.  A translation spreads these over
several tokens, and the function tokens ('and', 'on', 'them', 'the', 'will') have no reliable link to a whole rare word - they link to its CLITICS and pronouns, which occur thousands of times and are therefore estimated
well.  So every word is described by its atoms and the lexicon is learned over atoms (word form, lemma, root, prefixes, pronoun suffix, subject person, tense): a token can be explained by the clitic of the right word
even when the word itself is rare, and the same atoms serve a translation in ANY language.
SOURCE.  Quranic Arabic Corpus morphology v0.4 (http://corpus.quran.com) in the Arabic-script fork https://github.com/mustafa0x/quran-morphology (quran-morphology.txt).  The corpus is distributed under the GNU General
Public License: Licence checked 2026-11-27: docs/LICENCES.md section 4 (GPL + terms of use of the upstream, the fork itself has no licence).  Word numbering = the engine's (77 429 words, every verse has the same count; positional match).
atoms of a word (strings):  W:<form without diacritics>  L:<lemma> (LP: a particle, LF: a demonstrative / relative)  R:<root>  PRE:<class>:<lemma> for each prefix (CONJ wa, REM fa, P bi/li/ka, DET al, FUT sa, EMPH la, NEG, INTG, VOC ya ...)  SUF:<person-gender-number> of a
pronoun suffix  VS:<pgn> subject of a verb  T:<PERF|IMPF|IMPV>  PRON:<pgn> for a stand-alone pronoun."""
import os,re,json,collections
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_DIAC=re.compile('[ً-ٰٟۖ-ۭـ ]')
def strip(t): return _DIAC.sub('',t).replace('ٱ','ا')
PGN=re.compile(r'^[123]?[MF]?[SDP]?$')
def build(src=ROOT+'/data/morph/quran-morphology.txt',out=ROOT+'/data/morph/atoms.json'):
    words=collections.defaultdict(lambda: collections.defaultdict(list))
    for ln in open(src,encoding='utf8'):
        loc,form,tag,feat=ln.rstrip('\n').split('\t'); s,a,w,k=loc.split(':'); words[f'{s}:{a}'][int(w)].append((form,tag,feat.split('|')))
    res={}
    for key,ws in words.items():
        lst=[]
        for w in sorted(ws):
            at=['W:'+strip(''.join(f for f,_,_ in ws[w]))]
            for form,tag,feats in ws[w]:
                lem=next((x[4:] for x in feats if x.startswith('LEM:')),''); root=next((x[5:] for x in feats if x.startswith('ROOT:')),'')
                pgn=next((x for x in feats if x and PGN.match(x) and x not in ('M','F','S','D','P','MS','MP','FS','FP','MD','FD')),None)
                gn=next((x for x in feats if x in ('M','F','MS','MP','FS','FP','MD','FD')),None)
                if 'PREF' in feats:
                    cls=next((x for x in feats if x not in ('PREF',) and not x.startswith('LEM:')),'P'); at.append(f'PRE:{cls}:{strip(lem)}')
                elif 'SUFF' in feats:
                    at.append('SUF:'+(pgn or gn or 'X'))
                else:
                    if lem: at.append(('LP:' if tag=='P' else ('LF:' if any(x in feats for x in ('DEM','REL')) else 'L:'))+strip(lem))      # LP = a particle (preposition, conjunction, negation ...), LF = a demonstrative / relative: FUNCTION atoms
                    if root: at.append('R:'+root)
                    if 'PRON' in feats and pgn: at.append('PRON:'+pgn)
                    if tag=='V':
                        at.append('T:'+next((x for x in feats if x in ('PERF','IMPF','IMPV')),'V'))
                        if pgn: at.append('VS:'+pgn)
            lst.append(list(dict.fromkeys(at)))
        res[key]=lst
    os.makedirs(os.path.dirname(out),exist_ok=True); json.dump(res,open(out,'w'),ensure_ascii=False); return res
_A=None
def atoms(s,a,n=None):
    """list (one per word of verse s:a) of the atom lists"""
    global _A
    if _A is None:
        p=ROOT+'/data/morph/atoms.json'
        if not os.path.exists(p): build()
        _A=json.load(open(p))
    r=_A[f'{s}:{a}']
    return r if n is None or len(r)==n else [r[i] if i<len(r) else ['W:?'] for i in range(n)]
if __name__=="__main__":
    r=build(); print('verses',len(r),'words',sum(len(v) for v in r.values())); import sys
    for k in ('18:45','24:7','19:58'):
        print(k)
        for w in r[k][:8]: print('   ',w)

# ---------------------------------------------------------------- tightly bound word pairs (a caption boundary between them is a syntax error)
_TIGHT={}
def tight_pairs():
    """{ 's:a': string of one letter per gap between word i and i+1 }: '.' = no tight binding, otherwise the type of the binding, from the morphology table (valid for EVERY verse of the Quran, no list):
    A  a particle / preposition word and what follows (min | qabli, inna | allaha, an | ya'tiya)      B  a verb and its nominative subject noun (ya'tiya | yawmun)
    C  a noun in the construct state and its genitive (kitabu | allahi)      D  a noun and its adjective      E  a demonstrative / relative pronoun and what follows
    Found by 2:254 'ya'tiya | yawmun' (a Day comes) cut by the break model at p = 0.17 because the phrase was long: the editors break at such pairs in 12 of 524 cases, 9 of the 12 where the model's p >= 0.72."""
    if _TIGHT: return _TIGHT
    p=ROOT+'/data/morph/tight.json'
    if os.path.exists(p): _TIGHT.update(json.load(open(p))); return _TIGHT
    words=collections.defaultdict(lambda: collections.defaultdict(list))
    for ln in open(ROOT+'/data/morph/quran-morphology.txt',encoding='utf8'):
        loc,form,tag,feat=ln.rstrip('\n').split('\t'); s,a,w,k=map(int,loc.split(':')); words[(s,a)][w].append((tag,set(feat.split('|'))))
    def wf(s,a,w):
        segs=words[(s,a)][w]; stem=[x for x in segs if 'PREF' not in x[1] and 'SUFF' not in x[1]]; st=stem[0] if stem else segs[0]; f=st[1]
        return dict(tag=st[0],feat=f,det=any('DET' in x[1] for x in segs if 'PREF' in x[1]),suffix=any('SUFF' in x[1] for x in segs),case=next((c for c in ('NOM','ACC','GEN') if c in f),None))
    def ptype(s,a,i):
        x=wf(s,a,i); y=wf(s,a,i+1)
        if x['tag']=='P': return 'A'
        if x['tag']=='V' and y['tag']=='N' and y['case']=='NOM' and 'PRON' not in y['feat']: return 'B'
        if x['tag']=='N' and y['tag']=='N' and y['case']=='GEN' and not x['det'] and x['case'] and 'PN' not in x['feat'] and not x['suffix']: return 'C'
        if y['tag']=='N' and 'ADJ' in y['feat'] and x['tag']=='N': return 'D'
        if x['tag']=='N' and ('DEM' in x['feat'] or 'REL' in x['feat']): return 'E'
        return ''
    from qtext import Q
    out={}
    for s in Q:
        for v in Q[s]['verses']:
            n=len(v['words']); out[f"{s}:{v['ayah']}"]=''.join(ptype(int(s),v['ayah'],i) or '.' for i in range(1,n))
    json.dump(out,open(p,'w')); _TIGHT.update(out); return _TIGHT
