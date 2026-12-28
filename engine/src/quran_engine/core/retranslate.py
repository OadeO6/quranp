"""Change the translation of an already built JSON WITHOUT redoing the audio: the captions (their word ranges and times) stay exactly as they are, only the text under the Arabic is rebuilt, by the same code as the
pipeline (qjson2.fill_translations).   usage: retranslate.py <in.json | dir> <out.json | dir> --translation id[,id...]   (the first id is primary: `en`; several ids add `tr` {id: text} and `translations`)
       --sentence-captions: the whole sentence(s) of the translation under every caption (tools/sentences.py); without it, one piece per caption (also for an input built with sentences)"""
import sys,os,json,glob,argparse
sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
import qjson2 as QJ, translation as TRN
def retranslate(J,translations=None,sentences=False):
    tids=TRN.ids(translations); segs=[]
    for sg in J['segments']:
        d=dict(type=sg['type'],ar=sg['ar'],start=sg['start'],end=sg['end'])
        if sg['type']=='verse': d['parts']=[[sg['surah'],sg['ayah'],*sg['word_range']]]+[[c['surah'],c['ayah'],*c['word_range']] for c in sg.get('continues',[])]
        segs.append(d)
    QJ.fill_translations(segs,tids,sentences)
    if sentences:
        import sentences as SN; SN.fit_all(segs,tids)          # the reading-speed rule needs the caption times, which this JSON has
    out=json.loads(json.dumps(J))
    for sg,d in zip(out['segments'],segs):
        sg['en']=d['en']; sg.pop('tr',None); sg.pop('hold',None)
        if d.get('hold'): sg['hold']=round(d['hold'],2)
        if len(tids)>1: sg['tr']={t:d['tr'][t] for t in tids}
    out['translation']=TRN.get(tids[0]).meta(); out.pop('translations',None)
    if len(tids)>1: out['translations']=[TRN.get(t).meta() for t in tids]
    out.pop('translation_mode',None)
    if sentences: out['translation_mode']='sentence'
    return out
if __name__=="__main__":
    ap=argparse.ArgumentParser(); ap.add_argument('inp'); ap.add_argument('out'); ap.add_argument('--translation',default=None); ap.add_argument('--force-unverified',action='store_true',help="allow sources whose status is 'unavailable'"); ap.add_argument('--sentence-captions',action='store_true',help='show the whole sentence of the translation under every caption instead of the piece for exactly its words'); a=ap.parse_args()
    if a.force_unverified: os.environ['QURAN_FORCE_UNVERIFIED']='1'
    try: TRN.ids(a.translation)
    except TRN.TranslationNotAllowed as e: sys.exit('error: '+str(e))
    if os.path.isdir(a.inp):
        os.makedirs(a.out,exist_ok=True)
        for f in sorted(glob.glob(a.inp+'/*.json')): json.dump(retranslate(json.load(open(f)),a.translation,a.sentence_captions),open(os.path.join(a.out,os.path.basename(f)),'w'),ensure_ascii=False,indent=1)
    else: json.dump(retranslate(json.load(open(a.inp)),a.translation,a.sentence_captions),open(a.out,'w'),ensure_ascii=False,indent=1)
