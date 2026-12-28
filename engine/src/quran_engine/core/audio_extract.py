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
class AudioInputError(Exception):
    """the input cannot be turned into audio.  .code is machine-readable, .message is for a person:
    file_not_found | empty_file | not_audio (not a readable audio / video file) | no_audio_stream (a video without an audio track) | decode_failed (ffmpeg stopped with an error) | no_audio_samples (decodes to nothing) | audio_too_short | tool_missing (ffprobe / ffmpeg not installed: an installation fault) | probe_timeout"""
    def __init__(self,code,message): super().__init__(message); self.code=code; self.message=message
def error_json(name,code,message):
    """the JSON a consumer reads when there is no result: `error` present = failure, nothing else in the file is a result (a result has `segments`)"""
    return dict(schema='quran-translation-timeline/1',error=dict(code=code,message=message),input=dict(file=name))
def json_warnings(info,duration_s=None):
    """warnings for summary.warnings from the extraction info: [{code,message}].  audio_shorter_than_declared = the file declares more audio than it decodes to (a truncated or damaged download: only the decodable part was
    processed) - only when the declared length is one the FILE states reliably (info['declared_reliable']: an MP4 edit list / media duration, an audio stream's own duration, or ffmpeg itself finding that file size and
    duration disagree), never a container-wide or bitrate-estimated one (an mkv whose video is longer than its audio, a VBR mp3 without a header).  audio_very_short = under one second of audio"""
    out=[]; got=info.get('got_s'); exp=info.get('expected_s')
    if got is not None and exp is not None and info.get('declared_reliable') and got<exp-max(1.0,0.02*exp):
        out.append(dict(code='audio_shorter_than_declared',message='the file declares %.1f s of audio but only %.1f s could be decoded (a truncated or damaged file?): the recitation after %.1f s, if any, was not processed'%(exp,got,got),decoded_seconds=round(got,2),declared_seconds=round(exp,2)))
    if info.get('phase_inverted'): out.append(dict(code='stereo_out_of_phase',message='the two channels of this stereo file are out of phase (they cancel in a mono mix): the second channel was inverted before the mix, so the recitation is heard'))
    d=duration_s if duration_s is not None else got
    if d is not None and d<1.0:
        out.append(dict(code='audio_very_short',message='the audio is under one second long: nothing can be recognised in it'))
    return out
def _streams(src):
    """-> list of codec types of the streams ffprobe finds ([] when it cannot read the file as media).  JSON output: the csv output ends a line with a comma when the stream carries side data (ReplayGain, rotation) and
    'audio,' is not 'audio' - such files were refused as having no audio track"""
    try:
        r=subprocess.run(['ffprobe','-v','error','-show_entries','stream=codec_type','-of','json','file:'+os.path.abspath(src)],capture_output=True,text=True,timeout=120)
        return [x.get('codec_type','') for x in json.loads(r.stdout).get('streams',[]) if x.get('codec_type')]
    except FileNotFoundError: raise AudioInputError('tool_missing','ffprobe is not installed or not on the PATH (an installation fault, not a problem of the input)')
    except subprocess.TimeoutExpired: raise AudioInputError('probe_timeout','ffprobe did not answer within 120 s (a damaged or very slow input)')
    except Exception: return []
def check_input(src):
    """raise AudioInputError for an input that cannot be audio (checked before any decoding)"""
    if not os.path.exists(src): raise AudioInputError('file_not_found','the input file does not exist: '+src)
    if os.path.isdir(src): raise AudioInputError('not_audio','the input is a folder, not a file: '+src)
    if os.path.getsize(src)==0: raise AudioInputError('empty_file','the input file is empty (0 bytes)')
    st=_streams(src)
    if not st: raise AudioInputError('not_audio','the input is not a readable audio or video file (ffprobe finds no media in it)')
    if 'audio' not in st: raise AudioInputError('no_audio_stream','the file has no audio track (streams found: %s)'%', '.join(sorted(set(st))))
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
def _probe(src,flags=None):
    r=subprocess.run(['ffprobe','-v','warning','-select_streams','a:0','-show_entries','stream=sample_rate,duration','-show_entries','format=duration','-of','json','file:'+os.path.abspath(src)],capture_output=True,text=True)
    if flags is not None:
        flags['mismatch']='filesize and duration do not match' in r.stderr; flags['estimated']='Estimating duration from bitrate' in r.stderr
    try: j=json.loads(r.stdout)
    except Exception: return None,None,None
    st=(j.get('streams') or [{}])[0]; sr=int(st['sample_rate']) if st.get('sample_rate') else None
    def fl(x):
        try: return float(x)
        except Exception: return None
    return sr,fl(st.get('duration')),fl((j.get('format') or {}).get('duration'))
def plan(src):
    """-> dict(expected_s, edit=(S_src_samples, N_src_samples, pad_s, src_rate) or None, notes=[...])"""
    P=dict(expected_s=None,edit=None,notes=[],reliable=False); flags={}; sr,adur,fdur=_probe(src,flags); P['fallback_s']=adur or fdur
    P['reliable']=bool(flags.get('mismatch')) or (adur is not None and not flags.get('estimated')) or (fdur is not None and not flags.get('estimated') and set(_streams(src))=={'audio'})          # (an audio stream's own duration, or the container's when audio is all it holds; a video file's or an estimated one is not a statement about the audio)
    try: mp=mp4_info(src)
    except Exception as e: mp=None; P['notes'].append(f'mp4-parse-failed:{type(e).__name__}')
    if mp is None or not sr or not mp['movie_ts']: P['expected_s']=adur or fdur; return P
    snd=[t for t in mp['tracks'] if t['type']=='soun']
    if len(snd)!=1: P['notes'].append(f'unsupported:{len(snd)}-audio-tracks'); P['expected_s']=adur or fdur; return P
    t=snd[0]; mts=t['media_ts']; vts=mp['movie_ts']; E=[(d,m,r) for d,m,r in (t['elst'] or []) if d>0]; media_s=(t['media_dur']/mts) if (t['media_dur'] and mts) else None
    if media_s is not None: P['reliable']=True          # (MP4: the audio track's own media duration / edit list)
    if not E: P['expected_s']=media_s or adur or fdur; return P
    pad=0.0; seg=None
    if len(E)==1 and E[0][1]>=0 and E[0][2]==1.0: seg=E[0]
    elif len(E)==2 and E[0][1]==-1 and E[1][1]>=0 and E[0][2]==1.0 and E[1][2]==1.0: pad=E[0][0]/vts; seg=E[1]
    else: P['notes'].append('unsupported:edit-list'); P['expected_s']=adur or fdur; return P
    d,m,_=seg; start=m/mts; play=d/vts
    if media_s is not None: play=min(play,max(0.0,media_s-start))              # the audio track may be shorter than the declared presentation
    P['expected_s']=pad+play; P['edit']=(round(m*sr/mts),round(play*sr),pad,sr); return P
# ------------------------------------------------------------------ extraction
PHASE_MIX='pan=mono|c0=0.5*c0-0.5*c1'          # the mono mix of a stereo file whose second channel is inverted (see _phase_inverted)
def _run(src,wav,pre=(),af=None,invert=False):
    if invert: af=(af+',' if af else '')+PHASE_MIX
    cmd=[_ff(),'-v','error','-y',*pre,'-i','file:'+os.path.abspath(src),'-vn']+(['-af',af] if af else [])+['-ac','1','-ar',str(SR),wav]
    try: r=subprocess.run(cmd,capture_output=True,text=True)
    except FileNotFoundError: raise AudioInputError('tool_missing','ffmpeg is not installed or not on the PATH (an installation fault, not a problem of the input)')
    if r.returncode!=0: raise AudioInputError('decode_failed','ffmpeg could not decode the audio (exit %d): %s'%(r.returncode,(r.stderr.strip().splitlines() or ['no message'])[-1][:300]))
def _frames(wav):
    with wave.open(wav,'rb') as w: return w.getnframes()
def _pad_front(wav,n):
    with wave.open(wav,'rb') as w: p=w.getparams(); data=w.readframes(w.getnframes())
    with wave.open(wav,'wb') as w: w.setparams(p); w.writeframes(b'\0'*(2*n*p.nchannels)+data)
def _channels(src):
    """the number of channels of the first audio stream (0 when ffprobe cannot tell)"""
    try:
        r=subprocess.run(['ffprobe','-v','error','-select_streams','a:0','-show_entries','stream=channels','-of','json','file:'+os.path.abspath(src)],capture_output=True,text=True,timeout=120)
        return int(((json.loads(r.stdout).get('streams') or [{}])[0]).get('channels') or 0)
    except Exception: return 0
PHASE_SECONDS=120; PHASE_WEAK=0.5; PHASE_CORR=-0.3
def _phase_inverted(src):
    """True for a STEREO file whose two channels are out of phase: the mono mix (the mean of the channels, which every decoder does) cancels and the recording sounds like silence to the engine (a mono recording written to
    both channels with one of them inverted; a faulty microphone cable).  Judged on the first PHASE_SECONDS s: the mix is less than PHASE_WEAK of the louder channel and the channels are anti-correlated.  Never for a
    mono file, never for two unrelated channels (a voice on the left, music on the right: the mix keeps 0.7 of them)."""
    if _channels(src)!=2: return False
    import tempfile
    try:
        import numpy as np,soundfile as sf
        with tempfile.TemporaryDirectory() as td:
            st=td+'/s.wav'; r=subprocess.run([_ff(),'-v','error','-y','-i','file:'+os.path.abspath(src),'-vn','-t',str(PHASE_SECONDS),'-ac','2','-ar',str(SR),st],capture_output=True)
            if r.returncode!=0: return False
            x,_=sf.read(st,dtype='float32')
        if x.ndim!=2 or x.shape[1]!=2 or len(x)<SR: return False
        L,R=x[:,0].astype('float64'),x[:,1].astype('float64'); rl,rr=float(np.sqrt((L**2).mean())),float(np.sqrt((R**2).mean())); rm=float(np.sqrt((((L+R)/2)**2).mean()))
        if max(rl,rr)<1e-4: return False
        c=float((L*R).mean()/(rl*rr+1e-12))
        return rm<PHASE_WEAK*max(rl,rr) and c<PHASE_CORR
    except Exception: return False
def extract_legacy(src,wav):
    _run(src,wav); return dict(method='legacy',ffmpeg=ffmpeg_version(),warnings=[])
def extract_editlist(src,wav,P,invert=False):
    S,N,pad,sr=P['edit']; _run(src,wav,pre=('-ignore_editlist','1'),af=f'atrim=start_sample={S}:end_sample={S+N},asetpts=PTS-STARTPTS',invert=invert)
    if pad>0: _pad_front(wav,round(pad*SR))
    return S/sr,pad
def extract(src,wav):
    """-> info dict: method ('legacy' | 'raw+editlist'), skip_s, pad_s, expected_s, got_s, warnings (list), ffmpeg"""
    check_input(src)
    v=ffmpeg_version(); info=dict(method='legacy',skip_s=0.0,pad_s=0.0,expected_s=None,got_s=None,warnings=[],ffmpeg=v)
    import re; _n=lambda x:(re.match(r'\d+\.\d+(\.\d+)?',x) or [x])[0]
    if _n(v)!=_n(PINNED): info['warnings'].append(f'ffmpeg-version:{v}!=pinned:{PINNED}')
    P=plan(src); info['warnings']+=P['notes']; info['expected_s']=P['expected_s']; info['declared_reliable']=P.get('reliable',False)
    inv=_phase_inverted(src)
    if inv: info['phase_inverted']=True; info['warnings'].append('phase-inverted: the two channels cancel in the mono mix, the second was inverted')
    forced=os.environ.get('QURAN_EXTRACT')                          # 'legacy' | 'editlist' (tests / emergencies)
    if forced=='editlist' and P['edit']:
        info['skip_s'],info['pad_s']=extract_editlist(src,wav,P,inv); info['method']='raw+editlist'
    else:
        _run(src,wav,invert=inv)
    if _frames(wav)==0: raise AudioInputError('no_audio_samples','the audio track decodes to no samples at all')
    if _frames(wav)<SR//10: raise AudioInputError('audio_too_short','the audio is shorter than a tenth of a second (%d samples): there is nothing to recognise'%_frames(wav))
    got=_frames(wav)/SR; info['got_s']=got; exp=P['expected_s']
    if exp is not None and abs(got-exp)>TOL and info['method']=='legacy' and forced!='legacy':
        why=f'length-mismatch:got {got:.3f}s expected {exp:.3f}s'
        if P['edit']:
            info['skip_s'],info['pad_s']=extract_editlist(src,wav,P,inv); got2=_frames(wav)/SR
            if abs(got2-exp)<=TOL: info.update(method='raw+editlist',got_s=got2); info['warnings'].append(why+' -> re-extracted from the edit list')
            else: info['warnings'].append(why+' (edit-list re-extraction also off)'); info['got_s']=got2
        else: info['warnings'].append(why+' (no usable edit list to re-extract)')
        if info['warnings'] and os.environ.get('QURAN_STRICT_EXTRACT')=='1': raise RuntimeError(info['warnings'][-1])
    return info
if __name__=='__main__':
    print(json.dumps(extract(sys.argv[1],sys.argv[2]),indent=1))
