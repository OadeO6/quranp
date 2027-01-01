"""VERSE-LEVEL AUDIT of an engine result against a truth manifest: what would a viewer SEE that is wrong at the level of the verse?  (Round 27)

A word score says how many words are right; a viewer reads CAPTIONS, and a caption under the wrong verse (the translation of another verse, a reference that is not what was recited) is the worst thing the product can show.
Every caption word is placed in time and compared with the truth units (surah, ayah, start, end) around it:
  wrong_verse  the word lies strictly inside (0.3 s from both edges) a truth unit of ANOTHER verse that does not sound the same (a sound-twin, tools/twins.py, is the same verse for a viewer)
  phantom      the word lies where the truth has no unit within 0.6 s (a skipped part, a pause): shown words that were not recited
The basmala (1:1 captioned in a file whose truth does not list it) and words within 1 s of an edge of the recording (a clip cut inside a word) are not counted.
usage: python tools/verse_audit.py RESULT.json TRUTH.json          one recording
       python tools/verse_audit.py RESULT_DIR TRUTH_DIR            every RESULT_DIR/<id>.json with TRUTH_DIR/<id>.json
exit status 1 when anything is flagged"""
import sys,os,json,glob,collections
from quran_engine.core import twins as TW
def engine_words(J):
    """-> [(surah, ayah, word number, start, end, caption id)] of the verse captions of a result"""
    out=[]
    for s in J.get('segments',[]):
        if s.get('type')!='verse' or not s.get('word_range'): continue
        a,b=s['word_range']
        for i,(t0,t1) in enumerate(s['words']): out.append((s['surah'],s['ayah'],a+i,t0,t1,s['id']))
    return out
def twin(v1,v2):
    """the same verse for a viewer: identical, or verses that sound the same"""
    return v1==v2 or v2 in TW.TWINS.get(v1,()) or v1 in TW.TWINS.get(v2,())
def units_of(T): return [(u['surah'],u['ayah'],u['start'],u['end']) for u in T['units'] if not u.get('optional')]
def audit(J,units,edge=0.3,reach=0.6):
    """-> (wrong_verse, phantom): lists of (surah, ayah, word, time, caption id[, truth verses])"""
    ew=engine_words(J); wv=[]; ph=[]; dur=J.get('summary',{}).get('duration',1e9)
    for s,a,w,t0,t1,sid in ew:
        m=.5*(t0+t1)
        if (s,a)==(1,1) and w<=4 and not any(u[0]==1 and u[1]==1 for u in units): continue
        if m<1.0 or m>dur-1.0: continue
        near=[u for u in units if u[2]-reach<=m<=u[3]+reach]
        if not near: ph.append((s,a,w,round(m,1),sid)); continue
        if any(twin((s,a),(u[0],u[1])) for u in near): continue
        inside=[u for u in units if u[2]+edge<=m<=u[3]-edge]
        if inside: wv.append((s,a,w,round(m,1),sid,[(u[0],u[1]) for u in inside]))
    return wv,ph
def groups(items,gap=1.5):
    """runs of consecutive flagged words of one verse"""
    out=[]
    for it in sorted(items,key=lambda x:x[3]):
        if out and out[-1][-1][:2]==it[:2] and it[3]-out[-1][-1][3]<=gap: out[-1].append(it)
        else: out.append([it])
    return out
def main(argv):
    if len(argv)!=2: print(__doc__); return 2
    res,tru=argv; pairs=[]
    if os.path.isdir(res):
        for f in sorted(glob.glob(res+'/*.json')):
            t=os.path.join(tru,os.path.basename(f))
            if os.path.exists(t): pairs.append((os.path.basename(f)[:-5],f,t))
    else: pairs=[(os.path.basename(res)[:-5],res,tru)]
    tot=collections.Counter(); flagged=0
    for name,f,t in pairs:
        J=json.load(open(f)); units=units_of(json.load(open(t))); wv,ph=audit(J,units)
        tot['recordings']+=1; tot['words']+=len(engine_words(J)); tot['wrong_verse']+=len(wv); tot['phantom']+=len(ph)
        if wv or ph:
            flagged+=1; print(name,'| wrong_verse',[('%d:%d:%d'%g[0][:3],len(g),g[0][3]) for g in groups(wv)],'| phantom',[('%d:%d:%d'%g[0][:3],len(g),g[0][3]) for g in groups(ph)])
    print(dict(tot)); return 1 if flagged else 0
if __name__=='__main__': sys.exit(main(sys.argv[1:]))
