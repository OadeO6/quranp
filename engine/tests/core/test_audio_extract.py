"""Self-test of tools/audio_extract.py on synthetic inputs (run on any new machine:  python3 tests/test_audio_extract.py ).  Needs ffmpeg + ffprobe only."""
import os,sys,subprocess,tempfile
sys.path.insert(0,os.path.join(os.path.dirname(os.path.abspath(__file__)),'..','tools')); import audio_extract as AE
def ff(*a): subprocess.run(['ffmpeg','-v','error','-y',*a],check=True)
ok=True
def check(name,cond,extra=''):
    global ok; ok&=bool(cond); print(('PASS ' if cond else 'FAIL ')+name,extra)
with tempfile.TemporaryDirectory() as td:
    j=lambda n:os.path.join(td,n)
    ff('-f','lavfi','-i','sine=frequency=440:duration=12','-f','lavfi','-i','color=c=black:s=64x64:d=12:r=25','-c:a','aac','-c:v','libx264','-shortest',j('full.mp4'))      # AAC priming edit list
    ff('-ss','2.3456','-i',j('full.mp4'),'-t','6','-c','copy',j('cut.mp4'))                                                                                          # clip cut without re-encoding -> bigger edit-list skip
    ff('-f','lavfi','-i','sine=frequency=330:duration=7',j('plain.wav')); ff('-f','lavfi','-i','sine=frequency=330:duration=7','-c:a','libmp3lame',j('t.mp3')); ff('-f','lavfi','-i','sine=frequency=330:duration=7','-c:a','aac',j('t.m4a'))
    for n,exp in (('full.mp4',12.0),('cut.mp4',6.0),('plain.wav',7.0),('t.mp3',7.0),('t.m4a',7.0)):
        info=AE.extract(j(n),j('o.wav')); w=info['got_s']
        check(f'{n}: length {w:.3f}s ~ {exp}s, no warnings besides ffmpeg version',abs(w-exp)<0.1 and not [x for x in info['warnings'] if not x.startswith('ffmpeg-version')],f"method={info['method']} skip={info['skip_s']:.4f} warn={info['warnings']}")
    mp=AE.mp4_info(j('cut.mp4')); snd=[t for t in mp['tracks'] if t['type']=='soun'][0]
    check('cut.mp4 has an audio edit list with a skip (what the engine must honour)',snd['elst'] and snd['elst'][0][1]>0,str(snd['elst']))
    check('non-MP4 (wav) is not parsed as MP4',AE.mp4_info(j('plain.wav')) is None)
    os.environ['QURAN_EXTRACT']='editlist'; i1=AE.extract(j('cut.mp4'),j('e.wav')); os.environ.pop('QURAN_EXTRACT'); i2=AE.extract(j('cut.mp4'),j('l.wav'))
    check('edit-list method and plain ffmpeg agree on the cut clip (this machine)',abs(i1['got_s']-i2['got_s'])<0.05,f"{i1['got_s']:.3f} vs {i2['got_s']:.3f}")
    # ---- stereo files whose channels cancel in the mono mix (a mono recording written to both channels with one inverted, a faulty cable): the engine must hear the voice, and nothing else may change
    import numpy as np,soundfile as sf
    rng=np.random.RandomState(5); n=16000*20; t=np.arange(n)/16000.0; voice=(0.3*np.sin(2*np.pi*220*t)*(1+0.5*np.sin(2*np.pi*3*t))+0.02*rng.randn(n)).astype('float32'); other=(0.3*np.sin(2*np.pi*330*t)).astype('float32')
    sf.write(j('st_ok.wav'),np.stack([voice,voice],1),16000)                       # in phase
    sf.write(j('st_inv.wav'),np.stack([voice,-voice],1),16000)                     # out of phase
    sf.write(j('st_unrel.wav'),np.stack([voice,other],1),16000)                    # unrelated channels (a voice and music)
    sf.write(j('st_mono.wav'),voice,16000)
    rms=lambda f: float(np.sqrt((sf.read(f,dtype='float32')[0]**2).mean()))
    i_ok=AE.extract(j('st_ok.wav'),j('o1.wav')); i_inv=AE.extract(j('st_inv.wav'),j('o2.wav')); i_un=AE.extract(j('st_unrel.wav'),j('o3.wav')); i_mo=AE.extract(j('st_mono.wav'),j('o4.wav'))
    check('an out-of-phase stereo file is heard (the mono mix keeps the voice, rms %.3f vs %.3f of the in-phase file)'%(rms(j('o2.wav')),rms(j('o1.wav'))),rms(j('o2.wav'))>0.7*rms(j('o1.wav')) and i_inv.get('phase_inverted') is True)
    check('and the JSON says so (stereo_out_of_phase)',[w['code'] for w in AE.json_warnings(i_inv)]==['stereo_out_of_phase'],AE.json_warnings(i_inv))
    check('an in-phase stereo file, a file with unrelated channels and a mono file are untouched (no warning, the ordinary ffmpeg mix)',not any(i.get('phase_inverted') for i in (i_ok,i_un,i_mo)) and not any(AE.json_warnings(i) for i in (i_ok,i_un,i_mo)))
    ff('-i',j('st_unrel.wav'),'-vn','-ac','1','-ar','16000',j('ref_un.wav'))
    a=sf.read(j('o3.wav'),dtype='float32')[0]; b=sf.read(j('ref_un.wav'),dtype='float32')[0]; check('the ordinary mix of unrelated channels equals plain ffmpeg -ac 1 sample for sample',len(a)==len(b) and float(np.abs(a-b).max())==0.0,(len(a),len(b)))
print('ALL PASS' if ok else 'SOME FAILED'); sys.exit(0 if ok else 1)
