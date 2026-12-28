"""Language profiles: everything about HOW TO READ THE TEXT of a translation, kept apart from the splitting algorithm (tools/sahih_split2.py), so a source in any language can be cut by the same code.

A profile answers, for the tokens of ONE translation:
  core(t)         the letters of a token (lower case, no punctuation; unicode aware, so Latin / Cyrillic / Arabic-script / ... all work)
  norm(t)         the key a token has in the lexicon (English: stem + synonyms; others: the letters)
  is_func(t)      a function word / punctuation-only token: its link to an Arabic word is not reliable (flags used by the explain-away and the guards)
  dang            a caption never ENDS on these ('the', 'of', 'and' / 'yang', 'dan', 'di')
  conj            a new clause STARTS here, so a caption may end right before ('and', 'but', 'which' / 'maka', 'jika', 'karena')
  glosses(s,a)    the language's own word-by-word gloss of each Arabic word of verse (s,a): the supervision of the lexicon (English: the corpus glosses; any other language: data/glosses/<lang>.json,
                  tools/fetch_glosses.py)
Two kinds of profile:
  EnglishProfile   the hand-written lists and the stemmer the engine was calibrated with (tools/sahih_split.py): used for every English source, so the default output is bit-identical.
  LearnedProfile   for any other language (or QURAN_PROFILE=learned): the sets are LEARNED from the translator's own text - a word that is almost never followed by the translator's punctuation (the, of, and /
                   yang, dan, di) is a poor place to end a caption; a word that often follows punctuation starts a clause - and saved to data/profiles/<id>.json, where they can be read and corrected by hand
                   (a file with "locked": true is never rewritten).  Nothing in it is specific to a language, so adding a language needs its verse file and (optionally) its glosses, no code."""
from quran_engine.places import DATA
import os,re,json,hashlib,functools,collections
CLAUSE=re.compile(r"[,;:.\-—–!?\"”»।॥۔،؛؟]$")          # a token that ends with one of these ends a clause in the translator's own punctuation (a lone closing bracket does NOT: brackets mark insertions)
LEARN_VERSION=3                                          # bump when the way the sets are learned changes: older data/profiles/<id>.json are relearned
LEARN=dict(min_doc=0.015,end_dang=0.03,end_soft=0.12,start_conj=0.20,end_conj=0.10)       # thresholds of the learned sets (documented in docs/ISSUES.md Round 10)
H_FUNC=6.0          # a token is a FUNCTION word when its alignment to the Arabic is spread over many words: entropy (nats) of P(arabic word | token) >= H_FUNC (the 99th percentile of tokens is ~5.5; 'Allah' 5.4, 'the' 7.5, Hindi 'ke' 7.2, 'aakash' (sky) 3.2)
HEAD_INITIAL_MAX=-25.0  # word-order typology LEARNED from the text: (share of clauses that END on a function word) - (share that START with one), in points; English / French / Indonesian -35..-51, Hindi -9, Urdu +2
import unicodedata
_ARABIC_SCRIPT_FOLD=str.maketrans({'\u064a':'\u06cc','\u0649':'\u06cc','\u0643':'\u06a9','\u0640':None})     # Arabic-script spelling variants of ONE letter (round 13: the Persian edition mixes Arabic yeh / alef maksura / kaf with the Persian forms: 9 % of its word types were duplicates): yeh, kaf; tatweel dropped.  Only the token KEY changes, never the shown text
_PRES_FORMS=re.compile('[\uFB50-\uFDF9\uFE70-\uFEFF]+')          # Arabic PRESENTATION forms (a typesetter's glyph shapes: the Junagarhi edition has 187 word types spelled with them, e.g. the isolated zah in 'zalim') are the ordinary letters for the token key; only the key changes, never the shown text
def _core_generic(t):
    """the letters of a token, in ANY script: keep letters, combining marks (Devanagari vowel signs, Arabic-script diacritics), digits and the apostrophe; drop punctuation, symbols, spaces.  (Python's \\w drops the combining marks, which corrupts Hindi.)"""
    t=_PRES_FORMS.sub(lambda m:unicodedata.normalize('NFKC',m.group(0)),t).lower().replace('’',"'").replace('‘',"'").translate(_ARABIC_SCRIPT_FOLD)
    return ''.join(c for c in t if c=="'" or unicodedata.category(c)[0] in 'LMN')
class _WordFinder:
    def findall(self,text): return [c for c in (_core_generic(x) for x in (text or '').split()) if c]
_WORD=_WordFinder()
def entropy_table(tr):
    """{lexicon token: entropy of its alignment over the Arabic words} from the source's EM lexicon (sahih_split2._lex): high = function word (spread over many Arabic words), low = content word"""
    import math; from quran_engine.core import sahih_split2 as SS
    TT_,_=SS._lex(tr); s={}; sl={}
    for a,d in TT_.items():
        for e,p in d.items():
            if p>0: s[e]=s.get(e,0.0)+p; sl[e]=sl.get(e,0.0)+p*math.log(p)
    return {e:math.log(s[e])-sl[e]/s[e] for e in s}
class Profile:
    lang='xx'; name='base'
    dang=frozenset(); conj=frozenset(); soft=frozenset(); func=frozenset()
    punct_end=re.compile(r"[,;:.\-—–!?\"”»।॥۔،؛؟]$")
    def core(self,t): return _core_generic(t)
    def norm(self,t): return self.core(t)
    def is_func(self,t): c=self.core(t); return c=='' or c in self.func
    def gloss_tokens(self,text): return [self.norm(x) for x in _WORD.findall(text or '')]
    def glosses(self,s,a,n):
        """per Arabic word of verse (s,a): the list of normalised gloss tokens ([] when the language has no glosses)"""
        return [[] for _ in range(n)]
class EnglishProfile(Profile):
    """the profile the engine was calibrated with: sahih_split's stemmer / synonyms / FUNC and sahih_split2's cue lists, UNCHANGED (bit-identical default output)"""
    lang='en'; name='english'
    def __init__(self):
        from quran_engine.core import sahih_split as EN
        self._EN=EN
        self.dang=frozenset('the a an of to in on at by for with from and but or so then that which who whom if as than not no is are was were be been being will shall would should can could may might do does did this these those his her their our your my its whose what whatever whoever when while because'.split())
        self.conj=frozenset('and but so then or for that which who whom when while because if as nor until unless although thus whoever whatever whether yet'.split())
        self.punct_end=re.compile(r"[,;:.\-—!?\"”]$")
    def core(self,t): return self._EN.core(t)
    def norm(self,t): return self._EN.norm(t)
    def is_func(self,t): return self._EN.is_func(t)
    def glosses(self,s,a,n):
        from quran_engine.core.qtext import Q
        ws=Q[str(s)]['verses'][a-1]['words']
        return [[self._EN.norm(x) for x in re.findall(r"[A-Za-z']+",(w.get('g') or ''))] for w in ws]
class LearnedProfile(Profile):
    name='learned'
    def __init__(self,tr,lang=None,norm=None):
        self.lang=lang or tr.language; self.tr=tr
        d=self._load(tr); self._raw=d; self.params=d['params']; self._gl=None; self._memo={}; self._normf=norm
    # The cue sets come from the translator's PUNCTUATION (a token never followed by it cannot end a clause), but punctuation is sparse in some languages (Hindi, Urdu: only verbs end a clause, so every noun looked
    # 'never clause-final': 'Allah', 'sky', 'fire' were in `dang`).  A cue set is therefore restricted to FUNCTION words, found from the ALIGNMENT, not from a list: tokens whose alignment is spread over many Arabic words.
    def _H(self):
        if 'H' not in self._memo: self._memo['H']=entropy_table(self.tr)
        return self._memo['H']
    def _fun(self,key):
        if key not in self._memo:
            H=self._H(); n=self._normf or self.norm; thr=self.params.get('min_entropy',H_FUNC)
            self._memo[key]=frozenset(w for w in self._raw[key] if H.get(n(w),H.get(w,-1.0))>=thr)
        return self._memo[key]
    dang=property(lambda self:self._fun('dang')); soft=property(lambda self:self._fun('soft')); conj=property(lambda self:self._fun('conj')); func=property(lambda self:self.dang|self.soft)
    def _clause_stats(self):
        """per normalised token: occurrences and clause-START occurrences (first token of a clause = text between the translator's clause punctuation), over the whole source"""
        if 'cs' not in self._memo:
            n_={}; st_={}; nc=0; stf=enf=0; H=self._H(); n=self._normf or self.norm; thr=self.params.get('min_entropy',H_FUNC)
            for s_,a_ in self.tr.verse_keys():
                cl=[]; cur=[]
                for t in self.tr.text(s_,a_).split():
                    cur.append(t)
                    if CLAUSE.search(t): cl.append(cur); cur=[]
                if cur: cl.append(cur)
                for c in cl:
                    ks=[n(t) for t in c]
                    for j,k in enumerate(ks):
                        if not k: continue
                        n_[k]=n_.get(k,0)+1
                        if j==0: st_[k]=st_.get(k,0)+1
                    if len(c)>=3:
                        nc+=1; stf+=H.get(n(c[0]),H.get(_core_generic(c[0]),-1.0))>=thr; enf+=H.get(n(c[-1]),H.get(_core_generic(c[-1]),-1.0))>=thr
            self._memo['cs']=(n_,st_,100.0*(enf-stf)/max(1,nc))
        return self._memo['cs']
    @property
    def orphan(self):
        """tokens that attach to the token BEFORE them (postpositions, case markers, final auxiliaries of head-final languages: Hindi 'mein', 'se', 'ka', 'hai'), so a caption must not START with one: function tokens (alignment entropy) that never open a
        clause in the translator's own text.  Empty for head-initial languages (their function words attach forward and may legitimately never open a clause: 'of', 'to')."""
        if 'orphan' not in self._memo:
            if self.head_initial: self._memo['orphan']=frozenset()
            else:
                n_,st_,_=self._clause_stats(); H=self._H(); thr=self.params.get('min_entropy',H_FUNC)
                self._memo['orphan']=frozenset(w for w,c in n_.items() if c>=30 and H.get(w,-1.0)>=thr and st_.get(w,0)/c<=0.01)
        return self._memo['orphan']
    @property
    def head_initial(self):
        """word-order typology, learned: in a head-initial language (English, French, Indonesian) a clause STARTS with function words (and, who, the, de, yang) and ends on content; in a head-final one (Hindi, Urdu: postpositions,
        auxiliaries) clauses end on function words as often as they start with them.  (clause = text between the translator's clause punctuation)"""
        if 'hi' not in self._memo: self._memo['hi']=self._clause_stats()[2]<HEAD_INITIAL_MAX
        return self._memo['hi']
    @property
    def edge_dang(self):
        """the tokens a caption must not END on: head-initial languages: every function cue word (they attach to what follows); head-final languages: only the clause-starting ones (and, if, that: postpositions attach to what PRECEDES them
        and may end a caption)"""
        return self.dang if self.head_initial else (self.dang&self.conj)
    @staticmethod
    def _texts(tr): return [tr.text(s,a) for s,a in tr.verse_keys()]
    @staticmethod
    def learn(texts,P=LEARN):
        n=collections.Counter(); ne=collections.Counter(); na=collections.Counter(); docs=collections.Counter()
        for v in texts:
            toks=v.split(); seen=set()
            for i,t in enumerate(toks):
                c=_core_generic(t)
                if not c: continue
                n[c]+=1; seen.add(c)
                if CLAUSE.search(t) or i==len(toks)-1: ne[c]+=1
                if i==0 or CLAUSE.search(toks[i-1]): na[c]+=1
            docs.update(seen)
        N=len(texts); freq=[c for c in n if docs[c]/N>=P['min_doc']]
        dang=sorted(c for c in freq if ne[c]/n[c]<=P['end_dang'])
        soft=sorted(c for c in freq if P['end_dang']<ne[c]/n[c]<=P['end_soft'])
        conj=sorted(c for c in freq if na[c]/n[c]>=P['start_conj'] and ne[c]/n[c]<P['end_conj'])
        return dict(dang=dang,soft=soft,conj=conj,params=dict(P))
    def _load(self,tr):
        path=f"{DATA}/profiles/{tr.id}.json"; texts=self._texts(tr); h=hashlib.sha1('\n'.join(texts).encode()).hexdigest()[:16]
        if os.path.exists(path):
            d=json.load(open(path))
            if d.get('locked') or (d.get('text_hash')==h and d.get('version')==LEARN_VERSION): return d
        d=self.learn(texts); d.update(id=tr.id,language=tr.language,text_hash=h,version=LEARN_VERSION,locked=False)
        os.makedirs(os.path.dirname(path),exist_ok=True); json.dump(d,open(path,'w'),ensure_ascii=False,indent=1); return d
    def glosses(self,s,a,n):
        if self.lang=='en':                              # English: the corpus glosses carried by the verse data (same source as EnglishProfile, tokenised with this profile)
            from quran_engine.core.qtext import Q
            return [[self.norm(x) for x in _WORD.findall(w.get('g') or '')] for w in Q[str(s)]['verses'][a-1]['words']]
        if self._gl is None:
            p=f"{DATA}/glosses/{self.lang}.json"; self._gl=json.load(open(p)) if os.path.exists(p) else {}
            if not self._gl and not getattr(LearnedProfile,'_warned',set()).__contains__(self.lang):
                LearnedProfile._warned=getattr(LearnedProfile,'_warned',set())|{self.lang}
                import sys; print(f"langprofile: no word-by-word glosses for '{self.lang}' (data/glosses/{self.lang}.json, tools/fetch_glosses.py): the lexicon is learned from the verse text alone",file=sys.stderr)
        g=self._gl.get(f'{s}:{a}')
        if not g or len(g)!=n: return [[] for _ in range(n)]
        return [[self.norm(x) for x in _WORD.findall(t or '')] for t in g]
class EnglishPlusProfile(EnglishProfile):
    """EnglishProfile + the sets learned from the source's own punctuation (hand lists miss 'after', 'have', 'they', 'he' ...): the hand cue lists stay, the learned ones are ADDED"""
    name='english+learned'
    def __init__(self,tr):
        super().__init__(); self._L=LearnedProfile(tr,'en',norm=lambda w:self.norm(w)); self._hd=self.dang; self._hc=self.conj
    dang=property(lambda self:self._hd|self._L.dang,lambda self,v:setattr(self,'_hd',v)); conj=property(lambda self:self._hc|self._L.conj,lambda self,v:setattr(self,'_hc',v))
    @property
    def _learned_func(self): return self._L.func
    head_initial=True
    @property
    def edge_dang(self): return self.dang
    def is_func(self,t): return self._EN.is_func(t) or self._EN.core(t) in self._learned_func
    def core(self,t): return self._EN.core(t.replace('’',"'").replace('‘',"'"))          # earth’s (curly) and earth's (straight) are the same token
    def norm(self,t):
        t=self.core(t)
        t=re.sub(r"'s?$","",t)                                                            # possessives: earth's -> earth, God's -> god, servants' -> servants
        if len(t)>4 and t.endswith('ies'): t=t[:-3]+'y'            # skies -> sky, enemies -> enemy (the stemmer alone gave 'ski' and the gloss 'sky' never matched)
        return self._EN.norm(t)
    def glosses(self,s,a,n):
        from quran_engine.core.qtext import Q
        return [[self.norm(x) for x in re.findall(r"[A-Za-z']+",(w.get('g') or ''))] for w in Q[str(s)]['verses'][a-1]['words']]
@functools.lru_cache(maxsize=None)
def for_translation(tr):
    """the default source: EnglishProfile (calibrated, bit-identical); any other English source: EnglishPlusProfile; any other language: LearnedProfile.  env QURAN_PROFILE=english|learned forces one for every source (used to validate the mechanism)"""
    from quran_engine.core.translation import DEFAULT
    mode=os.environ.get('QURAN_PROFILE','')
    base=for_translation_base(tr)
    if tr.id==DEFAULT: return base
    from quran_engine.core import chunks as CHK
    return ParseTyped(base,tr.id) if CHK.available(tr.id) else base          # a source whose phrase structure is known: which tokens cannot end / start a caption comes from the parse
def for_translation_base(tr):
    from quran_engine.core.translation import DEFAULT
    mode=os.environ.get('QURAN_PROFILE','')
    if tr.language=='en' and mode not in ('learned',):
        if mode=='english' or tr.id==DEFAULT: return EnglishProfile()           # the default source keeps the profile the engine was calibrated with (bit-identical output)
        return EnglishPlusProfile(tr)                                            # every other English source: the hand lists + the cue words learned from ITS punctuation
    return LearnedProfile(tr)
class ParseTyped:
    """the profile of a source with a dependency parse (tools/chunks.py): everything of the language profile it wraps, except the sets of tokens that cannot END a caption (`dang`, `edge_dang`) and cannot START one (`orphan`), which are read off the
    parse of the translator's own text (chunks.typology) instead of a hand list / punctuation statistics (Persian 'ra' is a postposition that ENDS its noun phrase; Indonesian 'orang-orang' is a noun)."""
    def __init__(self,base,tid): self._b=base; self._tid=tid; self.name=base.name+'+parse'
    def __getattr__(self,k): return getattr(self._b,k)
    @property
    def dang(self):
        from quran_engine.core import chunks as CHK; return CHK.typology(self._tid)[0]
    edge_dang=dang
    @property
    def orphan(self):
        from quran_engine.core import chunks as CHK; return CHK.typology(self._tid)[1]
