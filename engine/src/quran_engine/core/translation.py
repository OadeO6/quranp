"""Translation sources.  The text shown under the Arabic comes from selectable sources (env QURAN_TRANSLATION = one id or a comma list, the first is the primary; default 'sahih_international'; or the `translations`
argument of the pipeline / `--translation` of the CLI).  Everything that is specific to a SOURCE lives in its file, everything that is specific to a LANGUAGE in tools/langprofile.py:
  data/translations/<id>.json   {"id","edition","language","translator","insert":["(",")"] | null,"basmala","istiadha","source":{...},"verses":{"1:1":"text",...}}
  data/glosses/<lang>.json      the language's word-by-word glosses (optional but recommended: tools/fetch_glosses.py)
  data/profiles/<id>.json       learned cue sets of a non-English language (written on first use, can be edited and locked)
  data/ibm_<id>.pkl             the EM lexicon of the source (Arabic word <-> target-language word affinities), built from the source's own text on first use (~1 min; tools/build_translation.py builds it ahead)
ADDING A SOURCE:  tools/import_quran_com.py <quran.com resource id> <id> "<edition>" --translator "<name>" --language <iso> [--insert "(" ")"]   (or tools/import_translation.py <tanzil.txt> ...), then
tools/build_translation.py <id>, then QURAN_TRANSLATION=<id>.  The default source (Sahih International) is read from data/quran.json (field 'sahih') so its behaviour is unchanged.
The break-probability model is trained on features of the DEFAULT source's alignment: it keeps using that internally whatever translation is displayed, so the SEGMENTATION never depends on the translation."""
import os,json,functools,glob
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
    for i,e in d['sources'].items():
        if e['status'] not in STATUSES: raise SystemExit(f"{REGISTRY}: source '{i}' has status '{e['status']}', expected one of {STATUSES}")
    return d
def display_default(): return registry()['default']
def entry(tid): return registry()['sources'].get(tid)
def status(tid):
    e=entry(tid); return e['status'] if e else 'unavailable'
def _flag(name): return os.environ.get(name,'').strip().lower() in ('1','true','yes','on')
def policy_check(tids,force=None,strict=None):
    """the copyright policy of the translation sources.  available: always allowed.  unclear: allowed (the credit goes into the JSON), refused only in strict mode.  unavailable (needs the rights holder's explicit permission, or not assessed): refused unless
    force (--force-unverified / QURAN_FORCE_UNVERIFIED=1 / worker field force_unverified).  strict (--strict-copyright / QURAN_STRICT_COPYRIGHT=1): ONLY 'available' sources, and strict wins over force.  Raises TranslationNotAllowed."""
    force=_flag('QURAN_FORCE_UNVERIFIED') if force is None else force; strict=_flag('QURAN_STRICT_COPYRIGHT') if strict is None else strict
    bad=[]
    for t in tids:
        st=status(t)
        if strict and st!='available': bad.append(f"'{t}' is {st} (strict copyright mode allows only 'available' sources)")
        elif st=='unavailable' and not force: bad.append(f"'{t}' is unavailable: it needs the rights holder's explicit permission"+('' if entry(t) else ' (not in the source registry: not assessed)')+" - use --force-unverified only if that permission exists")
    if bad: raise TranslationNotAllowed('translation refused by the copyright policy: '+'; '.join(bad)+f".  Allowed without any flag: {', '.join(i for i in registry()['sources'] if status(i)!='unavailable')}.  See docs/LICENCES.md, `python tools/translation.py` lists every source with its status.")
NO_INSERT=('\x01','\x02')            # delimiters that never occur: a source whose translator marks no insertions
ISTIADHA={'en':"I seek refuge in Allah from Satan, the outcast.",'id':"Aku berlindung kepada Allah dari godaan setan yang terkutuk.",'hi':"मैं धिक्कारे हुए शैतान से अल्लाह की शरण माँगता हूँ।",'ur':"میں شیطان مردود سے اللہ کی پناہ مانگتا ہوں۔"}
class Translation:
    def __init__(self,id,edition,language,insert,basmala,istiadha,verses,ibm_path,translator=None,source=None):
        self.id,self.edition,self.language,self.insert,self.basmala,self.istiadha,self._v,self.ibm_path=id,edition,language,tuple(insert or NO_INSERT),basmala,istiadha,verses,ibm_path
        self.translator=translator; self.source=source or {}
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
    return Translation(d['id'],d['edition'],lang,d.get('insert'),d.get('basmala') or v.get('1:1'),d.get('istiadha') or ISTIADHA.get(lang,ISTIADHA['en']),v,f'{ROOT}/data/ibm_{tid}.pkl',translator=d.get('translator'),source=d.get('source'))
def ids(spec=None,force=None,strict=None):
    """the selected source ids, primary first: spec (a list or a comma string) or env QURAN_TRANSLATION; none given = [display_default()] (Yusuf Ali).  Every id is checked against the copyright policy (policy_check): a refused source raises TranslationNotAllowed."""
    spec=os.environ.get('QURAN_TRANSLATION','') if spec is None else spec
    out=[x.strip() for x in (spec.split(',') if isinstance(spec,str) else spec) if x and x.strip()] or [display_default()]
    policy_check(out,force,strict); return out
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
def listing():
    """every source the engine supports with its policy status, for `--list-translations`: registry entries (installed or not) and installed files that are not in the registry (status unavailable: not assessed)"""
    inst={i['id']:i for i in available()}; rows=[]
    for i,e in registry()['sources'].items():
        rows.append(dict(id=i,status=e['status'],language=e.get('language') or inst.get(i,{}).get('language'),translator=e.get('translator') or inst.get(i,{}).get('translator'),installed=i in inst,default=(i==display_default()),reference=(i==registry()['reference']),credit=e.get('credit'),basis=e.get('basis')))
    for i,x in inst.items():
        if i not in registry()['sources']: rows.append(dict(id=i,status='unavailable',language=x['language'],translator=x.get('translator'),installed=True,default=False,reference=False,credit=None,basis='not in data/translation_sources.json: not assessed'))
    order={s:n for n,s in enumerate(STATUSES)}
    return sorted(rows,key=lambda r:(order[r['status']],r['id']))
def print_listing(file=None):
    import sys; f=file or sys.stdout
    print(f"{'id':22s} {'status':12s} {'lang':4s} {'in use':14s} translator",file=f)
    for r in listing():
        flags=','.join(x for x,c in (('DEFAULT',r['default']),('reference',r['reference']),('not installed',not r['installed'])) if c)
        print(f"{r['id']:22s} {r['status']:12s} {str(r['language']):4s} {flags:14s} {r['translator']}",file=f)
    print("\nstatus: available = usable freely | unclear = usable, credit is written into the JSON | unavailable = needs explicit permission: refused unless --force-unverified.   --strict-copyright = only 'available'.   Basis: docs/LICENCES.md",file=f)
if __name__=="__main__":
    import sys
    if '--json' in sys.argv[1:]: print(json.dumps(listing(),ensure_ascii=False,indent=1))
    else: print_listing()
