"""Dip-and-reattack features for every adjacent word boundary of an output: dip depth (below BOTH neighbouring peaks), dip width, onset rise."""
import sys,glob,pickle,warnings,json; warnings.filterwarnings('ignore')
_ENGINE_ROOT=__import__('os').path.dirname(__import__('os').path.dirname(__import__('os').path.abspath(__file__)))          # where THIS copy of the engine is (never a fixed path: a copy on another machine / folder must not import the original)
sys.path.insert(0,_ENGINE_ROOT+'/tools')
import numpy as np
from qtext import WORDS
R=_ENGINE_ROOT; FR=0.01
def feats(vf,a,b):
    L=vf.level; n=len(L)
    lo=int(max(0,a['end']-0.35)/FR); hi=int(min(n*FR,b['start']+0.12)/FR)
    if hi-lo<8: return None
    seg=L[lo:hi]; im=lo+int(np.argmin(seg)); mn=float(L[im])
    pre=float(L[max(0,im-60):max(1,im-3)].max()) if im>3 else mn      # loudest point in the 0.6 s before the dip
    post=float(L[im+3:min(n,im+40)].max()) if im+3<n else mn          # loudest point in the 0.4 s after
    dip=min(pre,post)-mn
    thr=mn+0.5*dip; w0=im
    while w0>lo and L[w0]<thr: w0-=1
    w1=im
    while w1<hi and L[w1]<thr: w1+=1
    width=(w1-w0)*FR
    rise=float(L[min(n-1,im+15)]-mn)                                  # level 150 ms after the dip minimum
    return dict(dip=round(dip,1),width=round(width,2),rise=round(rise,1),t=round(im*FR,2),gap=round(b['start']-a['end'],2))
if __name__=='__main__':
    rows=[]
    for f in sorted(glob.glob(R+'/work/analysis2/v2_*.pkl')):
        an=pickle.load(open(f,'rb')); k=an['k']; vf=an['vf']
        ws=sorted([w for sp in an['spans'] for w in sp['words'] if WORDS[w['g']][0]>0],key=lambda w:w['start'])
        for a,b in zip(ws,ws[1:]):
            if b['start']-a['end']<0.12: continue
            ft=feats(vf,a,b)
            if ft: ft.update(video=k[:8],a=WORDS[a['g']][1:3],b=WORDS[b['g']][1:3],pause=bool(vf.pauses_in(a['end']-0.05,b['start']+0.05,0.3))); rows.append(ft)
    json.dump(rows,open(R+'/work/dip_features.json','w'),default=str)
    print(len(rows))
    for r in rows:
        if r['video']=='9c8e3fd5' and 11<r['t']<23: print(r)
