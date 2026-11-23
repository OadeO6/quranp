"""v2 JSON builder: caption timing from the voice-flow layer (pause/sound-end based), repeat flags from real back-jumps.
(derived from qjson.py; schema unchanged: quran-translation-timeline/1)"""
import sys,json,numpy as np
sys.path.insert(0,'/home/ubuntu/quran_exp/engine1-fork/tools')
from qtext import WORDS,Q,FORMULA_TEXT,VERSE_START
import sahih_split2 as SS
import boundary_data as BD
import tail as TL
STEXT={'basmala':"In the name of Allah, the Entirely Merciful, the Especially Merciful.",'istiadha':"I seek refuge in Allah from Satan, the expelled [from His mercy]."}
HOLD_MAX=0.6; HOLD_FRAC=0.5
END_PAUSE_MIN=0.12      # a dip must last this long to count as the end of the sound (caption end)
def r2(x): return round(float(x),2)
def phrase_text(ws):
    """ws: list of seq word dicts (same type). returns (type, parts, ar, en, ayah_end)"""
    g0=WORDS[ws[0]['g']]
    if g0[0]<=0:
        nm='istiadha' if g0[0]==-1 else 'basmala'
        return nm,None,' '.join(FORMULA_TEXT[nm][WORDS[w['g']][2]-1] for w in ws),STEXT[nm],False
    parts=[]
    for w in ws:
        s,a,i=WORDS[w['g']]
        if parts and parts[-1][0]==s and parts[-1][1]==a and parts[-1][3]+1==i: parts[-1][3]=i
        else: parts.append([s,a,i,i])
    ar=[];en=[]
    for s,a,i0,i1 in parts:
        v=Q[str(s)]['verses'][a-1]
        ar.append(' '.join(v['words'][i-1]['u'] for i in range(i0,i1+1)))
        e_=SS.english_for(s,a,i0,i1); lo=i0
        while not e_.strip() and lo>1:          # crossing alignment (e.g. 'the former creation'): the word has no English of its own -> use the smallest range that has
            lo-=1; e_=SS.english_for(s,a,lo,i1)
        hi=i1; nk_=len(Q[str(s)]['verses'][a-1]['words'])
        while not e_.strip() and hi<nk_:        # first word without own English: extend to the right instead
            hi+=1; e_=SS.english_for(s,a,i0,hi)
        en.append(e_)
    last=parts[-1]; nk=len(Q[str(last[0])]['verses'][last[1]-1]['words'])
    return 'verse',parts,' '.join(ar),' '.join(en),last[3]==nk
def build(k,an,ranges,duration=None,video_name=None):
    seq=BD.seq_of(an); dur=an['dur'] if duration is None else duration
    segs=[]; seen={}
    for n,(i,j) in enumerate(ranges):
        ws=seq[i:j+1]; typ,parts,ar,en,aend=phrase_text(ws)
        segs.append(dict(i=i,j=j,type=typ,parts=parts,ar=ar,en=en,ayah_end=aend,ws=ws))
    # display times (v2): start = first word onset; end = end of the sound after the last word (floor-relative pauses from the
    # voice-flow layer, so slowly fading holds are not cut early), plus the fitted hold convention
    vf=an.get('vf')
    for n,sg in enumerate(segs):
        ws=sg['ws']; start=ws[0]['start']; last=ws[-1]; nxt=seq[sg['j']+1]['start'] if sg['j']+1<len(seq) else None
        p=vf.pause_from(last['end']-0.05,END_PAUSE_MIN) if vf is not None else None
        if nxt is not None:
            if p is not None and p['t0']<nxt-0.02: sound_end=max(p['t0'],last['start']+0.1); room=nxt-p['t0']
            else: sound_end=nxt-0.05; room=0.0
        else:
            sound_end=max(p['t0'],last['start']+0.1) if p is not None else last['end']+0.3; room=(p['dur'] if p is not None else 0.5)
        if not (p is not None and p['t0']<last['end']): sound_end=max(sound_end,last['end']+0.05)   # a word estimated to end inside a pause really ends at the pause
        hold=min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0
        end_old=min(sound_end+(min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0),(nxt-0.03) if nxt is not None else 1e9)
        if TL.ON:                                                  # held tail: the sound may go on after the last letter (see tools/tail.py)
            lim=(nxt-0.05) if nxt is not None else dur
            e=TL.held_tail_end(an,start,last['end'],lim,sound_end,nxt)
            if e>sound_end+0.05:
                sound_end=e; p2=vf.pause_from(e-0.05,END_PAUSE_MIN) if vf is not None else None; room=(p2['dur'] if p2 is not None else 0.5) if nxt is None else max(0.0,nxt-e)
                if p2 is not None and nxt is not None: room=min(room,p2['dur'])
                sg['tail_end']=e
        hold=min(HOLD_MAX,HOLD_FRAC*room) if room>0 else 0.0
        end=sound_end+hold
        if nxt is not None: end=min(end,nxt-0.03)
        if TL.ON and 'tail_end' in sg: end=max(end,end_old)                   # a held tail can only make the caption LONGER
        sg['start']=start; sg['end']=min(dur,max(end,last['end']+0.1))
    if TL.HEAD:                            # held head: a sung / sustained opening of the first word precedes its first letter (tools/tail.py); never earlier than the previous caption's end
        for n,sg in enumerate(segs):
            floor=(segs[n-1]['end']+0.05) if n>0 else 0.0
            a0=TL.held_head_start(an,sg['start'],floor)
            if a0<sg['start']-0.1: sg['head_start']=sg['start']; sg['start']=a0; sg['ws'][0]['start']=a0
    for n in range(1,len(segs)):          # no overlap
        if segs[n]['start']<segs[n-1]['end']: segs[n-1]['end']=max(segs[n-1]['start']+0.1,segs[n]['start'])
    out=[]; surah_secs={}; tot=0.0; covered_ranges=[]
    for n,sg in enumerate(segs,1):
        d=dict(id=n,type=sg['type'])
        if sg['type']=='verse':
            p=sg['parts']; d.update(surah=p[0][0],ayah=p[0][1],word_range=[p[0][2],p[0][3]])
            if len(p)>1: d['continues']=[dict(surah=s,ayah=a,word_range=[a0,a1]) for s,a,a0,a1 in p[1:]]
            g0=VERSE_START[(p[0][0],p[0][1])]+p[0][2]-1; rep=sum(1 for (a_,b_) in covered_ranges if a_<=g0<=b_)
            if rep: d['repeat']=rep
            covered_ranges.append((g0,VERSE_START[(p[-1][0],p[-1][1])]+p[-1][3]-1))
        d.update(start=r2(sg['start']),end=r2(sg['end']),ar=sg['ar'],en=sg['en'])
        if sg['type']=='verse': d['ayah_end']=bool(sg['ayah_end'])
        ww=[[float(w['start']),float(w['end'])] for w in sg['ws']]
        for i_ in range(1,len(ww)):                    # word times must be non-overlapping and increasing
            if ww[i_][0]<ww[i_-1][1]: ww[i_-1][1]=max(ww[i_-1][0],ww[i_][0])
        d['words']=[[r2(a_),r2(b_)] for a_,b_ in ww]
        out.append(d)
        dd=sg['end']-sg['start']; tot+=dd
        if sg['type']=='verse':
            for s,a,a0,a1 in sg['parts']:
                surah_secs.setdefault(s,dict(secs=0.0,ayahs=set(),segs=0))
                surah_secs[s]['segs']+=1; surah_secs[s]['ayahs'].add(a)
            # split display time across parts proportional to word counts
            nw=sum(a1-a0+1 for s,a,a0,a1 in sg['parts'])
            for s,a,a0,a1 in sg['parts']: surah_secs[s]['secs']+=dd*(a1-a0+1)/nw
    # per-verse coverage
    cov={}
    for sg in segs:
        if sg['type']!='verse': continue
        for s,a,a0,a1 in sg['parts']:
            cov.setdefault((s,a),set()).update(range(a0,a1+1))
    verses=[dict(surah=s,ayah=a,words_recited=len(w),words_total=len(Q[str(s)]['verses'][a-1]['words']),complete=len(w)==len(Q[str(s)]['verses'][a-1]['words'])) for (s,a),w in sorted(cov.items(),key=lambda x:min(seg['i'] for seg in segs if seg['type']=='verse' and any((p[0],p[1])==x[0] for p in seg['parts'])))]
    surahs=[]
    for s,d_ in sorted(surah_secs.items(),key=lambda x:min(sg['i'] for sg in segs if sg['type']=='verse' and any(p[0]==x[0] for p in sg['parts']))):
        ay=sorted(d_['ayahs'])
        surahs.append(dict(surah=s,name_en=Q[str(s)]['name_en'],name_ar=Q[str(s)]['name_ar'],ayahs=[ay[0],ay[-1]],segments=d_['segs'],seconds=r2(d_['secs']),
            percent_of_video=r2(100*d_['secs']/dur) if dur else 0,percent_of_recitation=r2(100*d_['secs']/tot) if tot else 0))
    summary=dict(duration=r2(dur),recitation_seconds=r2(tot),recitation_percent=r2(100*tot/dur) if dur else 0,
        segments=len(out),surahs=surahs,verses=verses,repeated_segments=sum(1 for d in out if d.get('repeat')),
        has_basmala=any(d['type']=='basmala' for d in out),has_istiadha=any(d['type']=='istiadha' for d in out))
    return dict(schema='quran-translation-timeline/1',input=dict(file=video_name or k,duration=r2(dur)),translation=dict(language='en',edition='Sahih International'),summary=summary,segments=out)
