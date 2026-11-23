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
print('ALL PASS' if ok else 'SOME FAILED'); sys.exit(0 if ok else 1)
