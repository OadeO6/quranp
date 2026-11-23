"""Deterministic, SELF-CHECKING audio extraction: any audio/video file -> 16 kHz mono wav.

WHY (record): MP4/MOV files carry an EDIT LIST per track ("play D seconds starting at media sample M": encoder lead-in, clip cut without re-encoding).
ffmpeg versions apply it differently: 6.1 applies it once (correct), 5.1 twice -> 0.16 s too much cut from the start of ~18 % of our samples (every timestamp 0.16 s early,
first syllable can be lost).  The baseline audio was produced by ffmpeg 6.1.1 with `-vn -ac 1 -ar 16000`; that is still the PRIMARY extraction (so existing results stay identical), pinned by the
container image (Ubuntu 24.04 = ffmpeg 6.1.1).  Layers:
  1. extract exactly like the baseline (system / $QURAN_FFMPEG ffmpeg);
  2. SELF-CHECK: decoded length vs the presentation length the FILE declares (MP4 edit list + media duration, else the stream duration), tolerance TOL;
  3. if the check fails and the edit list is simple (none / one segment / one leading empty edit), RE-EXTRACT ourselves: `-ignore_editlist 1` (no edit-list logic of ffmpeg involved) +
     `atrim` of the exact skip at the source rate = the MP4 standard's presentation timeline; otherwise keep layer 1 and warn (never guess);
  4. an ffmpeg version other than the pinned one is reported as a warning.
Everything is returned in an info dict (method, skip_s, expected_s, got_s, warnings, ffmpeg); QURAN_STRICT_EXTRACT=1 raises on warnings of the length check.
stdlib only (runs in minimal containers).  usage: audio_extract.py in.mp4 out.wav  -> info as JSON"""
import os,sys,struct,subprocess,json,wave
SR=16000; TOL=0.05; PINNED='6.1.1'
def _ff(): return os.environ.get('QURAN_FFMPEG','ffmpeg')
def ffmpeg_version():
    try: return subprocess.run([_ff(),'-version'],capture_output=True,text=True).stdout.split('\n')[0].split(' Copyright')[0].replace('ffmpeg version ','').split(' ')[0]
    except Exception: return 'unknown'
# ------------------------------------------------------------------ MP4 box parsing (moov only)
def _boxes(b,off,end):
    while off+8<=end:
        sz,typ=struct.unpack('>I4s',b[off:off+8]); hdr=8
        if sz==1:
            if off+16>end: return
            sz=struct.unpack('>Q',b[off+8:off+16])[0]; hdr=16
        elif sz==0: sz=end-off
        if sz<hdr or off+sz>end: return
        yield typ.decode('latin1'),off+hdr,off+sz
        off+=sz
def _find(b,off,end,*path):
    for t,s,e in _boxes(b,off,end):
        if t==path[0]:
            if len(path)==1: yield s,e
            else: yield from _find(b,s,e,*path[1:])
def mp4_info(path):
    """None when the file is not MP4/MOV-like; else dict(movie_ts, tracks=[dict(type,media_ts,media_dur,elst)]), elst = [(segment_duration[movie ts], media_time[media ts], rate)]"""
    with open(path,'rb') as f:
        size=os.fstat(f.fileno()).st_size; off=0; moov=None
        while off+8<=size:
            f.seek(off); h=f.read(8); sz,typ=struct.unpack('>I4s',h); hdr=8
            if sz==1: sz=struct.unpack('>Q',f.read(8))[0]; hdr=16
            elif sz==0: sz=size-off
            if off==0 and typ not in (b'ftyp',b'moov',b'mdat',b'free',b'wide',b'skip',b'pnot'): return None
            if typ==b'moov': f.seek(off+hdr); moov=f.read(sz-hdr); break
            if sz<8: return None
            off+=sz
    if moov is None: return None
    out=dict(movie_ts=None,tracks=[])
    for s,e in _find(moov,0,len(moov),'mvhd'):
        v=moov[s]; out['movie_ts']=struct.unpack('>I',moov[s+(12 if v==0 else 20):s+(16 if v==0 else 24)])[0]
    for ts,te in _find(moov,0,len(moov),'trak'):
        tr=dict(type=None,media_ts=None,media_dur=None,elst=None)
        for s,e in _find(moov,ts,te,'mdia','mdhd'):
            v=moov[s]
            if v==0: tr['media_ts'],tr['media_dur']=struct.unpack('>II',moov[s+12:s+20])
            else: tr['media_ts']=struct.unpack('>I',moov[s+20:s+24])[0]; tr['media_dur']=struct.unpack('>Q',moov[s+24:s+32])[0]
        for s,e in _find(moov,ts,te,'mdia','hdlr'): tr['type']=moov[s+8:s+12].decode('latin1')
        for s,e in _find(moov,ts,te,'edts','elst'):
            v=moov[s]; n=struct.unpack('>I',moov[s+4:s+8])[0]; o=s+8; ent=[]
            for _ in range(n):
                if v==0: d,m,r=struct.unpack('>IiI',moov[o:o+12]); o+=12
                else: d,m,r=struct.unpack('>qqI',moov[o:o+20]); o+=20
                ent.append((d,m,r/65536.0))
            tr['elst']=ent
        out['tracks'].append(tr)
    return out
# ------------------------------------------------------------------ planning (what the FILE says the presentation is)
def _probe(src):
    r=subprocess.run(['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=sample_rate,duration','-show_entries','format=duration','-of','json','file:'+os.path.abspath(src)],capture_output=True,text=True)
    try: j=json.loads(r.stdout)
    except Exception: return None,None,None
    st=(j.get('streams') or [{}])[0]; sr=int(st['sample_rate']) if st.get('sample_rate') else None
    def fl(x):
        try: return float(x)
        except Exception: return None
    return sr,fl(st.get('duration')),fl((j.get('format') or {}).get('duration'))
def plan(src):
    """-> dict(expected_s, edit=(S_src_samples, N_src_samples, pad_s, src_rate) or None, notes=[...])"""
    P=dict(expected_s=None,edit=None,notes=[]); sr,adur,fdur=_probe(src); P['fallback_s']=adur or fdur
    try: mp=mp4_info(src)
    except Exception as e: mp=None; P['notes'].append(f'mp4-parse-failed:{type(e).__name__}')
    if mp is None or not sr or not mp['movie_ts']: P['expected_s']=adur or fdur; return P
    snd=[t for t in mp['tracks'] if t['type']=='soun']
    if len(snd)!=1: P['notes'].append(f'unsupported:{len(snd)}-audio-tracks'); P['expected_s']=adur or fdur; return P
    t=snd[0]; mts=t['media_ts']; vts=mp['movie_ts']; E=[(d,m,r) for d,m,r in (t['elst'] or []) if d>0]; media_s=(t['media_dur']/mts) if (t['media_dur'] and mts) else None
    if not E: P['expected_s']=media_s or adur or fdur; return P
    pad=0.0; seg=None
    if len(E)==1 and E[0][1]>=0 and E[0][2]==1.0: seg=E[0]
    elif len(E)==2 and E[0][1]==-1 and E[1][1]>=0 and E[0][2]==1.0 and E[1][2]==1.0: pad=E[0][0]/vts; seg=E[1]
    else: P['notes'].append('unsupported:edit-list'); P['expected_s']=adur or fdur; return P
    d,m,_=seg; start=m/mts; play=d/vts
    if media_s is not None: play=min(play,max(0.0,media_s-start))              # the audio track may be shorter than the declared presentation
    P['expected_s']=pad+play; P['edit']=(round(m*sr/mts),round(play*sr),pad,sr); return P
# ------------------------------------------------------------------ extraction
def _run(src,wav,pre=(),af=None):
    cmd=[_ff(),'-v','error','-y',*pre,'-i','file:'+os.path.abspath(src),'-vn']+(['-af',af] if af else [])+['-ac','1','-ar',str(SR),wav]
    subprocess.run(cmd,check=True)
def _frames(wav):
    with wave.open(wav,'rb') as w: return w.getnframes()
def _pad_front(wav,n):
    with wave.open(wav,'rb') as w: p=w.getparams(); data=w.readframes(w.getnframes())
    with wave.open(wav,'wb') as w: w.setparams(p); w.writeframes(b'\0'*(2*n*p.nchannels)+data)
def extract_legacy(src,wav):
    _run(src,wav); return dict(method='legacy',ffmpeg=ffmpeg_version(),warnings=[])
def extract_editlist(src,wav,P):
    S,N,pad,sr=P['edit']; _run(src,wav,pre=('-ignore_editlist','1'),af=f'atrim=start_sample={S}:end_sample={S+N},asetpts=PTS-STARTPTS')
    if pad>0: _pad_front(wav,round(pad*SR))
    return S/sr,pad
def extract(src,wav):
    """-> info dict: method ('legacy' | 'raw+editlist'), skip_s, pad_s, expected_s, got_s, warnings (list), ffmpeg"""
    v=ffmpeg_version(); info=dict(method='legacy',skip_s=0.0,pad_s=0.0,expected_s=None,got_s=None,warnings=[],ffmpeg=v)
    import re; _n=lambda x:(re.match(r'\d+\.\d+(\.\d+)?',x) or [x])[0]
    if _n(v)!=_n(PINNED): info['warnings'].append(f'ffmpeg-version:{v}!=pinned:{PINNED}')
    P=plan(src); info['warnings']+=P['notes']; info['expected_s']=P['expected_s']
    forced=os.environ.get('QURAN_EXTRACT')                          # 'legacy' | 'editlist' (tests / emergencies)
    if forced=='editlist' and P['edit']:
        info['skip_s'],info['pad_s']=extract_editlist(src,wav,P); info['method']='raw+editlist'
    else:
        _run(src,wav)
    got=_frames(wav)/SR; info['got_s']=got; exp=P['expected_s']
    if exp is not None and abs(got-exp)>TOL and info['method']=='legacy' and forced!='legacy':
        why=f'length-mismatch:got {got:.3f}s expected {exp:.3f}s'
        if P['edit']:
            info['skip_s'],info['pad_s']=extract_editlist(src,wav,P); got2=_frames(wav)/SR
            if abs(got2-exp)<=TOL: info.update(method='raw+editlist',got_s=got2); info['warnings'].append(why+' -> re-extracted from the edit list')
            else: info['warnings'].append(why+' (edit-list re-extraction also off)'); info['got_s']=got2
        else: info['warnings'].append(why+' (no usable edit list to re-extract)')
        if info['warnings'] and os.environ.get('QURAN_STRICT_EXTRACT')=='1': raise RuntimeError(info['warnings'][-1])
    return info
if __name__=='__main__':
    print(json.dumps(extract(sys.argv[1],sys.argv[2]),indent=1))
