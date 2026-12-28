"""Translation sources.  The text shown under the Arabic comes from selectable sources (env QURAN_TRANSLATION = one id or a comma list, the first is the primary; default 'sahih_international'; or the `translations`
argument of the pipeline / `--translation` of the CLI).  Everything that is specific to a SOURCE lives in its file, everything that is specific to a LANGUAGE in tools/langprofile.py:
  data/translations/<id>.json   {"id","edition","language","translator","insert":["(",")"] | null,"basmala","istiadha","source":{...},"verses":{"1:1":"text",...}}
  data/glosses/<lang>.json      the language's word-by-word glosses (optional but recommended: tools/fetch_glosses.py)
  data/profiles/<id>.json       learned cue sets of a non-English language (written on first use, can be edited and locked)
  data/ibm_<id>.pkl             the EM lexicon of the source (Arabic word <-> target-language word affinities), built from the source's own text on first use (~1 min; tools/build_translation.py builds it ahead)
ADDING A SOURCE:  tools/import_quran_com.py <quran.com resource id> <id> "<edition>" --translator "<name>" --language <iso> [--insert "(" ")"]   (or tools/import_translation.py <tanzil.txt> ...), then
tools/build_translation.py <id>, then QURAN_TRANSLATION=<id>.  The default source (Sahih International) is read from data/quran.json (field 'sahih') so its behaviour is unchanged.
The break-probability model is trained on features of the DEFAULT source's alignment: it keeps using that internally whatever translation is displayed, so the SEGMENTATION never depends on the translation."""
import os,re,json,functools,glob
ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT='sahih_international'      # the engine's internal REFERENCE source: segmentation, the break model and the pivot align against it.  NOT the source shown when none is specified: that is registry()['default'] (display_default())
REGISTRY=ROOT+'/data/translation_sources.json'
STATUSES=('available','unclear','unavailable')
class TranslationNotAllowed(ValueError):
    """a requested translation source is refused by the copyright policy (see policy_check)"""
@functools.lru_cache(maxsize=None)
def registry():
    """data/translation_sources.json: {'default','reference','sources':{id: entry}}; every entry has id, status (available | unclear | unavailable), credit, basis, origin ...  A source that is not listed counts as 'unavailable' (not assessed)."""
    d=json.load(open(REGISTRY)); d['sources']={e['id']:e for e in d['sources']}
    for i,e in list(d['sources'].items())+[(o['id'],o) for o in d.get('origins',[])]:
        if e['status'] not in STATUSES: raise SystemExit(f"{REGISTRY}: '{i}' has status '{e['status']}', expected one of {STATUSES}")
    return d
def origins():
    """where the texts and data come from (providers of translations, the Arabic text, glosses, morphology) with their terms and status: informational, not selectable by a request"""
    return registry().get('origins',[])
def planned(tid):
    """a source that is registered (status and terms recorded) but whose text is not installed yet"""
    e=entry(tid); return bool(e and e.get('planned') and not os.path.exists(f'{ROOT}/data/translations/{tid}.json'))
def display_default(): return registry()['default']
def entry(tid): return registry()['sources'].get(tid)
def status(tid):
    e=entry(tid); return e['status'] if e else 'unavailable'
def _flag(name): return os.environ.get(name,'').strip().lower() in ('1','true','yes','on')
def policy_check(tids,force=None):
    """the copyright policy of the translation sources: ONE flag.  available and unclear sources work by default (the credit goes into the JSON).  unavailable ones (they need the rights holder's explicit permission, or are not assessed) are refused unless
    force (--force-unverified / QURAN_FORCE_UNVERIFIED=1 / worker field force_unverified).  Raises TranslationNotAllowed."""
    force=_flag('QURAN_FORCE_UNVERIFIED') if force is None else force
    bad=[]
    for t in tids:
        st=status(t)
        if st=='unavailable' and not force: bad.append(f"'{t}' is unavailable: it needs the rights holder's explicit permission"+('' if entry(t) else ' (not in the source registry: not assessed)')+" - use --force-unverified only if that permission exists")
    if bad: raise TranslationNotAllowed('translation refused by the copyright policy: '+'; '.join(bad)+f".  Allowed without any flag: {', '.join(i for i in registry()['sources'] if status(i)!='unavailable')}.  See docs/LICENCES.md, `python tools/translation.py` lists every source with its status.")
NO_INSERT=('\x01','\x02')            # delimiters that never occur: a source whose translator marks no insertions
FORMULA=(16,98,4,8)      # the isti'adha line of a source = the TRANSLATOR'S OWN rendering of 16:98 'fa-sta'idh billahi mina sh-shaytani r-rajim' (words 4-8), cut out of that translation by the same splitter as every caption: nothing is composed (round 12: the typed lines of yusuf_ali, abdel_haleem, hindi_umari, urdu_jalandhari, french_hamidullah were not any translator's wording).
def _final_clause(tr,piece):
    """the formula is the translator's FINAL CLAUSE of 16:98 ('when you read the Quran, | seek refuge ...'): it starts where the evidence of the tokens switches from the Arabic words 1-3 (fa-idha qara'ta l-qur'ana) to the words 4-8, read
    through the pivot alignment (tools/pivot.py): the boundary i that puts the most confident tokens on the right side (a head-final translator's splitter cut otherwise leaves the verb of the first clause on it: 'padhne lago, to ...',
    'parhne lago to ...', 'istedigin zaman once ...').  A boundary after the translator's own clause punctuation within 3 tokens wins over it.  Without pivot evidence the splitter's cut stays."""
    E=tr.text(*FORMULA[:2]).split(); P=piece.split()
    try:
        import pivot as PV
        from qtext import Q
        n=len(Q[str(FORMULA[0])]['verses'][FORMULA[1]-1]['words']); pa=PV.affinity_raw(FORMULA[0],FORMULA[1],tr.id,n)
    except Exception: pa=None
    if pa is None or pa.shape[0]!=len(E): return piece
    first=FORMULA[2]; late=[bool(int(row.argmax())+1>=first) for row in pa]; conf=[max(0.0,float(row.max())) for row in pa]
    punct=lambda i: bool(re.search(r"[,;:،؛、，][\"”’')\]»]*$",E[i-1]))
    score=lambda i: sum(c for l,c in zip(late[:i],conf[:i]) if not l)+sum(c for l,c in zip(late[i:],conf[i:]) if l)
    best=max(range(1,len(E)),key=lambda i:(round(score(i),2),punct(i),i))
    near=[i for i in range(1,len(E)) if punct(i) and abs(i-best)<=3]          # the translator's own clause punctuation next to that boundary is the clause boundary ('... pa.rhne lago, | to ...'; '... lis le Coran, | demande la protection')
    if near: best=min(near,key=lambda i:(abs(i-best),i))
    return ' '.join(E[best:])
class Translation:
    def __init__(self,id,edition,language,insert,basmala,istiadha,verses,ibm_path,translator=None,source=None):
        self.id,self.edition,self.language,self.insert,self.basmala,self._istiadha,self._v,self.ibm_path=id,edition,language,tuple(insert or NO_INSERT),basmala,istiadha,verses,ibm_path
        self.translator=translator; self.source=source or {}; self.bridged=0
    @property
    def istiadha(self):
        """the text of the opening formula 'a'udhu billahi mina sh-shaytani r-rajim'.  The built-in reference source has its own fixed line; every other source shows ITS OWN rendering of 16:98 (words 4-8), derived once (see FORMULA)"""
        if self._istiadha is None:
            import sahih_split2 as SS, qjson2 as QJ
            t=SS.english_for(*FORMULA[:2],*FORMULA[2:],self.id).strip() if self._v is not None else ''
            if t: t=_final_clause(self,t)
            self._istiadha=QJ._bal(t,self.id) if t else '…'
        return self._istiadha
    @property
    def open(self): return self.insert[0]
    @property
    def close(self): return self.insert[1]
    @property
    def profile(self):
        import langprofile; return langprofile.for_translation(self)
    def text(self,s,a):
        if self._v is None:
            from qtext import Q; return Q[str(s)]['verses'][a-1]['sahih']
        return self._v[f'{s}:{a}']
    def verse_keys(self):
        from qtext import Q
        return [(int(s),a+1) for s in sorted(Q,key=int) for a in range(len(Q[s]['verses']))]
    def meta(self):
        """what the JSON says about this source"""
        m=dict(id=self.id,language=self.language,edition=self.edition)
        if self.translator: m['translator']=self.translator
        if self.source: m['source']=self.source
        if self.bridged: m['bridged_verses']=self.bridged            # verses whose published text is one sentence for several verses: each shows its share (tools/bridges.py)
        e=entry(self.id); m['status']=e['status'] if e else 'unavailable'
        if e and e.get('credit'): m['credit']=e['credit']
        return m
    def __repr__(self): return f'Translation({self.id})'
@functools.lru_cache(maxsize=None)
def get(tid=None):
    tid=tid or ids()[0]
    if tid==DEFAULT:
        return Translation(DEFAULT,'Sahih International','en',('[',']'),"In the name of Allah, the Entirely Merciful, the Especially Merciful.","I seek refuge in Allah from Satan, the expelled [from His mercy].",None,ROOT+'/data/ibm.pkl',
            translator='Saheeh International',source=dict(name='Saheeh International (as in the engine data)'))
    p=f'{ROOT}/data/translations/{tid}.json'
    if not os.path.exists(p): raise SystemExit(f"translation '{tid}' not found: {p}.  Available: {', '.join(i['id'] for i in available())}")
    d=json.load(open(p)); v=d['verses']; lang=d.get('language','en')
    bp=f'{ROOT}/data/bridges/{tid}.json'; nb=0
    if os.path.exists(bp):                                           # verse bridges (tools/bridges.py): a translator who renders several verses as one sentence: each verse shows its share of it
        sh=json.load(open(bp))['text']; v=dict(v); v.update(sh); nb=len(sh)
    t=Translation(d['id'],d['edition'],lang,d.get('insert'),d.get('basmala') or v.get('1:1'),None,v,f'{ROOT}/data/ibm_{tid}.pkl',translator=d.get('translator'),source=d.get('source')); t.bridged=nb
    return t
def ids(spec=None,force=None):
    """the selected source ids, primary first: spec (a list or a comma string) or env QURAN_TRANSLATION; none given = [display_default()] (Yusuf Ali).  Every id is checked against the copyright policy (policy_check): a refused source raises TranslationNotAllowed."""
    spec=os.environ.get('QURAN_TRANSLATION','') if spec is None else spec
    out=[x.strip() for x in (spec.split(',') if isinstance(spec,str) else spec) if x and x.strip()] or [display_default()]
    policy_check(out,force)
    for t in out:
        if planned(t): raise TranslationNotAllowed(f"translation '{t}' is registered (status {status(t)}) but its text is not installed yet: see data/translation_sources.json and docs/LICENCES.md")
    return out
def available():
    """[{'id','edition','language','translator','status'}] of every installed source (the built-in reference source first)"""
    out=[dict(id=DEFAULT,edition='Sahih International',language='en',translator='Saheeh International',status=status(DEFAULT))]
    for p in sorted(glob.glob(ROOT+'/data/translations/*.json')):
        try:
            d=json.load(open(p)); out.append(dict(id=d['id'],edition=d['edition'],language=d.get('language','en'),translator=d.get('translator'),status=status(d['id'])))
        except Exception: pass
    return out
def register_source(id,language,translator,edition,origin,status='unavailable'):
    """record a newly imported source in data/translation_sources.json.  A new source is 'unavailable' (not assessed) until the owner sets its status after checking its licence (docs/LICENCES.md); an existing entry is never changed."""
    d=json.load(open(REGISTRY))
    if any(e['id']==id for e in d['sources']): return False
    d['sources'].append(dict(id=id,status=status,language=language,translator=translator,edition=edition,credit=f"Translation: {translator}.",basis='not assessed: check the licence, then set the status and the basis',origin=origin,decided='none yet'))
    json.dump(d,open(REGISTRY,'w'),ensure_ascii=False,indent=1); registry.cache_clear(); return True
def text_hash(tid):
    """sha1 of the text the engine reads for a source (verse texts after the verse-bridge shares): what every file built from it (lexicon, pivot, profile, neural alignment) must have been built from"""
    import hashlib
    t=get(tid); return hashlib.sha1('\n'.join(t.text(s,a) for s,a in t.verse_keys()).encode()).hexdigest()[:16]
def stamp_path(tid): return f'{ROOT}/data/stamps/{tid}.json'
def write_stamp(tid,**extra):
    """data/stamps/<id>.json: written by tools/build_translation.py at the end of a build; tools/check_data.py compares it with the current text (file times lie: a metadata-only rewrite of the text file is not a new text)"""
    os.makedirs(os.path.dirname(stamp_path(tid)),exist_ok=True)
    d=dict(id=tid,text_hash=text_hash(tid),built=__import__('time').strftime('%Y-%m-%d %H:%M'),**extra); json.dump(d,open(stamp_path(tid),'w'),indent=1); return d
def listing():
    """every source the engine supports with its policy status, for `--list-translations`: registry entries (installed or not) and installed files that are not in the registry (status unavailable: not assessed)"""
    inst={i['id']:i for i in available()}; rows=[]
    for i,e in registry()['sources'].items():
        rows.append(dict(id=i,status=e['status'],language=e.get('language') or inst.get(i,{}).get('language'),translator=e.get('translator') or inst.get(i,{}).get('translator'),installed=(i in inst),planned=bool(e.get('planned')),default=(i==display_default()),reference=(i==registry()['reference']),credit=e.get('credit'),basis=e.get('basis')))
    for i,x in inst.items():
        if i not in registry()['sources']: rows.append(dict(id=i,status='unavailable',language=x['language'],translator=x.get('translator'),installed=True,planned=False,default=False,reference=False,credit=None,basis='not in data/translation_sources.json: not assessed'))
    order={s:n for n,s in enumerate(STATUSES)}
    return sorted(rows,key=lambda r:(order[r['status']],r['id']))
def print_listing(file=None):
    import sys; f=file or sys.stdout
    print(f"{'id':22s} {'status':12s} {'lang':4s} {'in use':14s} translator",file=f)
    for r in listing():
        flags=','.join(x for x,c in (('DEFAULT',r['default']),('reference',r['reference']),('planned',r['planned'] and not r['installed'])) if c)
        print(f"{r['id']:22s} {r['status']:12s} {str(r['language']):4s} {flags:14s} {r['translator']}",file=f)
    print('\nwhere the texts and data come from (informational):',file=f); print(f"{'origin':24s} {'status':12s} {'kind':40s} used for",file=f)
    for o in origins(): print(f"{o['id']:24s} {o['status']:12s} {o['kind'][:40]:40s} {o['used_for'][:70]}",file=f)
    print("\nstatus: available = usable freely | unclear = usable, credit is written into the JSON | unavailable = needs explicit permission: refused unless --force-unverified.   Basis: docs/LICENCES.md",file=f)
if __name__=="__main__":
    import sys
    if '--json' in sys.argv[1:]: print(json.dumps(listing(),ensure_ascii=False,indent=1))
    else: print_listing()
