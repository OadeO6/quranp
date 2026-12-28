"""Dip-and-reattack features for every adjacent word boundary of an output: dip depth (below BOTH neighbouring peaks), dip width, onset rise."""
import sys,glob,pickle,warnings,json; warnings.filterwarnings('ignore')
import numpy as np
from quran_engine.core.qtext import WORDS
FR=0.01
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
