"""PHRASE STRUCTURE of the translations, so that a caption boundary never falls INSIDE a phrase (noun | postposition, preposition | noun, auxiliary | verb, article | noun, conjunction | conjunct, light verb | noun,
subject pronoun | verb).  The word lists of the edge repair (profile `dang` / `orphan`) cover only the function words that were learned or written; a dependency parse covers all of them in every language.
BUILD TIME ONLY (needs `pip install stanza` + its model, internet once): every verse of a source is parsed once with a Universal Dependencies parser (Stanza, tokens given as they are: our whitespace tokens, punctuation
split off for the parser and mapped back) and the raw parse (head token, relation, POS of every token) is stored in data/chunks/<id>.json.  RUN TIME: json only (no stanza): `flags(s,a,tid)` derives, for every token
boundary c (between token c-1 and token c), 0 = free, 1 = soft (a modifier and its head), 2 = strong (a function word and the word it belongs to), from the stored parse with the rules below; the rules can be
changed without parsing again.  A language without a parser (Bengali) gets the same file built from the profile's postposition / light-verb lists.
usage: python tools/chunks.py build <id> ... (dump the inputs; rules-only sources are finished here)  ->  modal run tools/modal_chunks.py --ids a,b (the parsing, GPU)  ->  python tools/chunks.py convert <id> ...   |   python tools/chunks.py show <id> <surah> <ayah>   |   python tools/chunks.py check [<id> ...]"""
import sys,os,re,json,hashlib,functools,collections,warnings; warnings.filterwarnings('ignore')
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE); sys.path.insert(0,HERE)
ON=os.environ.get('QURAN_CHUNKS','1')=='1'
STANZA_LANG={'en':'en','tr':'tr','fa':'fa','es':'es','de':'de','ru':'ru','fr':'fr','id':'id'}
# LICENCES OF THE PARSERS (docs/LICENCES.md section 11): a Stanza parser is a model trained on a Universal Dependencies treebank, and the treebank's licence follows the model.  Only parsers trained on treebanks with a licence that allows commercial
# use are used: English EWT (CC BY-SA 4.0), Spanish AnCora (CC BY 4.0), German GSD (CC BY-SA 4.0), French Sequoia (LGPL-LR), Indonesian CSUI (CC BY-SA 4.0), Turkish BOUN (CC BY-SA 4.0), Russian GSD (CC BY-SA 4.0), Persian PerDT (CC BY-SA 4.0).
# The Stanza defaults for Hindi (HDTB), Urdu (UDTB), Turkish (IMST) and Russian (SynTagRus) are trained on CC BY-NC-SA treebanks and were NOT kept; Hindi and Urdu have no other treebank, so they (like Bengali) get a grammar-rule phrase structure.
STANZA_PACKAGE={'en':'ewt','es':'ancora','de':'gsd','fr':'sequoia','id':'csui','tr':'boun','ru':'gsd','fa':'perdt'}
FUNC=frozenset('case aux aux:pass cop det det:poss mark cc cc:preconj fixed flat flat:name flat:foreign compound:prt compound:lvc compound:redup clf goeswith expl'.split())     # relations of a function word to the word it belongs to
FUNC_PLAIN=frozenset({'compound'})      # Hindi / Urdu (HDTB / UDTB) label light verbs and noun compounds 'compound'
NEG=frozenset({'neg'})
SOFT=frozenset('amod nummod nmod:poss advmod:emph'.split())
MAXSPAN=5          # a function word binds the tokens between it and its head only when they are at most this many tokens apart
_L=re.compile(r"^([\(\[«\"“‘'‘“\-—–]+)"); _R=re.compile(r"([\)\]»\"”’'’”,.;:!?।॥۔،؛؟…\-—–]+)$"); _END=re.compile(r"[.?!।॥۔؟…]+[\)\]»\"”’']*$")
def path(tid): return f'{ROOT}/data/chunks/{tid}.json'
def pretokenize(E):
    """our tokens -> (sentences of parser words, for each word the index of the token it came from, whether it is the token's core word).  Punctuation is split off so that the parser sees words."""
    sents=[]; cur=[]; src=[]; cur_src=[]
    for j,t in enumerate(E):
        m=_L.match(t); lead=m.group(1) if m else ''; r=t[len(lead):]; m2=_R.search(r) if r else None; trail=m2.group(1) if m2 else ''; core=r[:len(r)-len(trail)] if trail else r
        for ch in lead: cur.append(ch); cur_src.append((j,False))
        if core: cur.append(core); cur_src.append((j,True))
        elif not lead and not trail: cur.append(t); cur_src.append((j,True))
        for ch in trail: cur.append(ch); cur_src.append((j,False))
        if _END.search(t) and cur: sents.append((cur,cur_src)); cur=[]; cur_src=[]
    if cur: sents.append((cur,cur_src))
    return sents
def _verses(tid):
    import translation as TRN
    from sahih_split import etoks
    tr=TRN.get(tid); return tr,[(f'{s}:{a}',etoks(tr.text(s,a))) for s,a in tr.verse_keys()]
def dump_inputs(tid):
    """work/chunks_in/<id>.json = every sentence of every verse as a list of parser words (the container reads only this file)"""
    tr,V=_verses(tid); lang=STANZA_LANG.get(tr.language); sents=[]; package=STANZA_PACKAGE.get(tr.language)
    for k,E in V: sents+= [w for w,src in pretokenize(E)]
    os.makedirs(f'{ROOT}/work/chunks_in',exist_ok=True); json.dump(dict(id=tid,lang=lang,package=package,sents=sents),open(f'{ROOT}/work/chunks_in/{tid}.json','w'),ensure_ascii=False)
    print(f'{tid}: {len(sents)} sentences ({lang})')
def convert(tid,out_path=None):
    """work/chunks_out/<id>.json (head index, relation, POS of every parser word of every sentence, in the order of dump_inputs) -> data/chunks/<id>.json (one record per token of every verse)"""
    import translation as TRN
    tr,V=_verses(tid); res=json.load(open(out_path or f'{ROOT}/work/chunks_out/{tid}.json')); sent_parses=res['parses']; it=iter(sent_parses); out={}; bad=0
    for k,E in V:
        M=len(E); rec=[[-1,'dep','X'] for _ in range(M)]
        for w,src in pretokenize(E):
            words=next(it)
            if len(words)!=len(w): bad+=1; continue
            for wi,w_ in enumerate(words):
                head,rel,up=w_[0],w_[1],w_[2]; fe=w_[3] if len(w_)>3 else ''
                j,core=src[wi]
                if not core: continue
                hw=head-1; hj=src[hw][0] if hw>=0 else -1
                rec[j]=[hj if hj!=j else -1,rel,up,('R' if ('PronType=Rel' in fe or 'PronType=Int' in fe) else '')+('N' if ('Polarity=Neg' in fe and up in ('PART','ADV')) else '')]          # R = relative / interrogative pronoun, N = a negation PARTICLE / adverb ('ne', 'no', 'nicht', 'tidak': UD marks them advmod, not neg; a negated VERB form of Turkish / Persian is not a particle)
        out[k]=rec
    os.makedirs(os.path.dirname(path(tid)),exist_ok=True)
    json.dump(dict(id=tid,model=res.get('model'),text_hash=TRN.text_hash(tid),verses=out),open(path(tid),'w'),ensure_ascii=False,separators=(',',':'))
    print(f'{tid}: wrote {path(tid)} ({os.path.getsize(path(tid))//1024} KB) model {res.get("model")}; sentences with a length mismatch: {bad}')
# A language without a licence-clean parser (Hindi, Urdu, Bengali) gets its phrase structure from the GRAMMAR of the language - the closed classes that attach to a neighbour - plus the tokens the profile learned.  These are grammar lists, not lists derived from any video:
# postpositions and light / auxiliary verbs attach to the word BEFORE them (a caption cannot start with them); conjunctions and subordinators open the clause AFTER them (a caption cannot end on them).
def _hi_verbs():
    """the light / auxiliary verbs of Hindi in every inflected form (they attach to the word before them: 'iman | laye', 'sunaa | den', 'ho | gaya'): the paradigms of the stems that form compound verbs, generated from the grammar"""
    C=['कर','पड़','रख','डाल','उठ','बैठ','लग','चल','पहुँच','सक','चुक','रह','बन','मिल','निकल','भेज']; cend=['ना','ने','ता','ते','ती','तीं','े','ें','ो','ूँ','ूं','ेगा','ेगी','ेंगे','ेंगी','ूँगा','ूँगी','ोगे','ोगी','िए','िये','ा','ी','ीं','ाओ']
    A=['जा','आ','खा','पा','ला','दिखा','बता','सुना','समझा','बना']; aend=['ना','ने','ता','ते','ती','तीं','ए','एँ','एं','ओ','ऊँ','ऊं','एगा','एगी','एँगे','एँगी','ऊँगा','ऊँगी','ओगे','ओगी','इए','इये','या','यी','यीं','ये']
    E={'दे':['ना','ने','ता','ते','ती','तीं','','ं','ो','ँ','गा','गी','ंगे','ंगी','ूँ','ूँगा','ूँगी']+[''],'ले':['ना','ने','ता','ते','ती','तीं','','ं','ो','गा','गी','ंगे','ंगी','ूँ','ूँगा','ूँगी'],'हो':['ना','ने','ता','ते','ती','तीं','','ं','गा','गी','ंगे','ंगी','ऊँ','ऊँगा','ऊँगी']}
    out=set()
    for st in C: out|={st+e for e in cend}
    for st in A: out|={st+e for e in aend}
    for st,es in E.items(): out|={st[:-1]+('े' if st.endswith('े') else 'ो')+e if False else st+e for e in es}
    out|=set('गया गए गये गई गयी गईं गयीं आया आए आये आई आयी आईं आयीं किया किए किये की कीं दिया दिए दिये दी दीं लिया लिए लिये ली लीं हुआ हुए हुई हुईं था थे थी थीं है हैं हूँ हूं हो हों होगा होगी होंगे होंगी रहा रहे रही रहीं सका सके सकी सकते सकता सकती सकें चुका चुके चुकी दें दे दो दिया देना देने देता देते देती देगा देंगे लें लो ले लेना लेने लेता लेते लेती लेगा लेंगे चाहिए चाहिये'.split())
    return frozenset(out)
def _ur_verbs():
    """the light / auxiliary verbs of Urdu in every inflected form (Perso-Arabic script spellings)"""
    return frozenset(('کرنا کرنے کرتا کرتے کرتی کرتیں کرے کریں کرو کروں کیا کیے کئے کیجئے کیجیے دینا دینے دیتا دیتے دیتی دیتیں دے دیں دو دوں دیا دیے دیئے دی لینا لینے لیتا لیتے لیتی لے لیں لو لوں لیا لیے لی '
                      'جانا جانے جاتا جاتے جاتی جاتیں جائے جائیں جاؤ جاؤں گیا گئے گئی گئیں آنا آنے آتا آتے آتی آئے آئیں آؤ آؤں آیا آئی پڑنا پڑنے پڑتا پڑتے پڑے پڑی پڑیں پڑا رکھنا رکھتا رکھتے رکھے رکھو رکھا رکھی رکھیں '
                      'ڈالنا ڈالتا ڈالے ڈالو ڈالا ڈالی اٹھنا اٹھتا اٹھے اٹھو اٹھا بیٹھنا بیٹھے بیٹھو بیٹھا لگنا لگتا لگتے لگے لگا لگی لگیں چلنا چلتا چلتے چلے چلو چلا سکتا سکتے سکتی سکتیں سکے سکیں سکا '
                      'رہنا رہنے رہتا رہتے رہتی رہے رہیں رہو رہا رہی ہونا ہونے ہوتا ہوتے ہوتی ہو ہوں ہوا ہوئے ہوئی ہوئیں چکا چکے چکی بننا بنتا بنے بنو بنا بنی ملنا ملتا ملے ملو ملا ملی نکلنا نکلتا نکلے نکلو نکلا '
                      'ہے ہیں تھا تھے تھی تھیں گا گی گے').split())
RULE_LISTS={
 'hi':dict(
    left=frozenset('का की के को से में पर तक ने लिए लिये साथ बारे द्वारा बिना सिवा सिवाय अलावा ओर तरफ पास बाद पहले ऊपर नीचे अंदर बाहर सामने पीछे बीच दौरान कारण अनुसार भर समान वाला वाले वाली वालों वालियों भी ही मात्र कर'.split())|_hi_verbs(),
    right=frozenset('और तथा एवं या अथवा किंतु परंतु लेकिन मगर कि यदि अगर जब तब क्योंकि ताकि जो जिन जिस जिसे जिसने जिनके जिनको जिनमें जिनसे बल्कि हालाँकि हालांकि यद्यपि अन्यथा अर्थात् जबकि जैसे जैसा मानो चूँकि जहाँ जहां तथापि अतः इसलिए फिर '
                    'इस उस इन उन इसी उसी इन्हीं उन्हीं ऐसा ऐसे ऐसी वैसा वैसे वैसी इतना इतने इतनी उतना उतने उतनी कितना कितने कितनी जितना जितने जितनी किस किन किसी हर प्रत्येक हरेक कई अनेक अन्य दूसरा दूसरे दूसरी '
                    'अपना अपने अपनी मेरा मेरे मेरी तेरा तेरे तेरी हमारा हमारे हमारी तुम्हारा तुम्हारे तुम्हारी उसका उसके उसकी उनका उनके उनकी इसका इसके इसकी इनका इनके इनकी आपका आपके आपकी सारा सारे सारी पूरा पूरे पूरी कोई कुछ बहुत थोड़ा थोड़े थोड़ी अधिक '
                    'क्या क्यों कैसे कैसा कैसी कब कहाँ कौन न नहीं मत ऐ हे ओ'.split()),
    pron=frozenset('वह वे वो मैं हम तू तुम आप यह ये वही यही'.split()),
    gen=frozenset('का की के'.split()), gen_verb=frozenset(['की']), verb_after=frozenset('है हैं थी थीं हो होगी हुई गई गयी'.split())),          # nominative pronouns: a caption never ends on the subject that its verb follows (unless the pronoun is followed by a comma: an appositive / parenthesis comes next)
 'ur':dict(
    left=frozenset('کا کی کے کو سے میں پر تک نے لیے لئے ساتھ بارے بغیر سوا علاوہ طرف پاس بعد پہلے اوپر نیچے اندر باہر سامنے پیچھے درمیان وجہ مطابق والا والے والی والوں والیاں بھی ہی محض کر'.split())|_ur_verbs(),
    right=frozenset('اور یا مگر لیکن کہ اگر جب جو جس جنہوں جنہیں جن تاکہ کیونکہ حالانکہ جبکہ اگرچہ بلکہ گویا ورنہ چونکہ جہاں پھر پس نیز یعنی بجز '
                    'اس ان اسی انہی ایسا ایسے ایسی ہر کوئی کچھ کئی بہت بعض کس کن کسی اپنا اپنے اپنی میرا میرے میری تیرا تیرے تیری ہمارا ہمارے ہماری تمہارا تمہارے تمہاری ہمارا اتنا اتنے اتنی کتنا کتنے کتنی جتنا جتنے جتنی '
                    'کیا کیوں کیسے کیسا کیسی کب کہاں کون کدھر نہ نہیں مت اے'.split()),
    pron=frozenset('وہ وه ہم تم تو آپ یہ یہی وہی'.split()),
    gen=frozenset('کا کی کے'.split()), gen_verb=frozenset(['کی']), verb_after=frozenset('ہے ہیں تھی تھیں ہو ہوگی'.split()),
    neg=frozenset(['نہیں']),
    ctx_pron=frozenset(['میں']), ctx_before=frozenset('کہ اور تو اگر جب پھر مگر لیکن بلکہ'.split()),
    ctx_verb='کیا', ask_before=frozenset('وہ وه ہم تم تو آپ یہ یہی وہی انہیں انھیں تمہیں تمھیں ہمیں مجھے تجھے اسے کسے آخر بھلا بھی سو پس'.split()),          # Urdu 'kya' = 'what' (opens a question) AND 'kiya' = 'did' (closes a compound verb: 'paida | kiya'): the same spelling;
    ask_after=frozenset(['ہو'])),          # after a pronoun / particle, or before 'ho' ('tumhen kya ho gaya' = what happened to you), it is the question word
 'bn':dict(
    left=frozenset('জন্য থেকে কাছে মধ্যে সাথে সঙ্গে দিকে পর্যন্ত ছাড়া মতো মত দ্বারা উপর নিচে পরে আগে পূর্বে বিরুদ্ধে প্রতি নিকট সামনে পিছনে ভিতরে বাইরে কর্তৃক হিসেবে হিসাবে অনুযায়ী বদলে হতে '
                   'করে করা করতে করবে করো করুন করুক করেছে করেছিল করছে করছি করছ করেন করি করব করেছি করেছেন করত করল করলে করার '
                   'হয়ে হবে হয় হল হলো হয়েছে হয়েছিল হচ্ছে হও হোক হন হই হব হতো হত আছে আছেন ছিল ছিলেন থাকে থাকবে থাকা থাকবেন '
                   'দিয়ে দিন দিয়েছে দিয়েছি দেবে দেয় দেন নিয়ে নিন নেবে নেয় পারে পারেন পারবে পারি পারো উঠে পড়ে যায় যাবে যাচ্ছে গেল গেছে গিয়ে এসে আসে আসবে'.split()),
    right=frozenset('এবং আর কিন্তু অথবা বা যদি কারণ যেহেতু যখন তখন যে যারা যাদের যা যার যেন সুতরাং তাই ফলে নতুবা অন্যথায় তবে ও অতঃপর এরপর'.split()),
    pron=frozenset('আমি আমরা তুমি তোমরা সে তারা তিনি তাঁরা আপনি আপনারা এরা ওরা সেই আমিই আমরাই তুমিই তোমরাই তারাই তিনিই'.split()))}
def rule_parse(tid):
    """no parser (Hindi, Urdu, Bengali): the grammar lists above + the profile's left-attaching tokens.  Relation 'case' / 'aux' with the head = the token before (cannot start), 'cc' with the head = the token after (cannot end)"""
    import translation as TRN
    from sahih_split import etoks
    import sahih_split2 as SS
    tr=TRN.get(tid); PF=tr.profile; orph=getattr(PF,'orphan',frozenset()); L=RULE_LISTS.get(tr.language,{}); left=L.get('left',frozenset()); right=L.get('right',frozenset()); pron=L.get('pron',frozenset()); gen=L.get('gen',frozenset()); negb=L.get('neg',frozenset()); ctx_pron=L.get('ctx_pron',frozenset()); ctx_before=L.get('ctx_before',frozenset()); verb_after=L.get('verb_after',frozenset()); out={}
    cv=L.get('ctx_verb'); partners=set(); ask_before=L.get('ask_before',frozenset()); ask_after=L.get('ask_after',frozenset())
    def only_verb(E,j):          # an auxiliary, the end of the clause or of the verse follows: the question word cannot stand there
        if any(t_.rstrip('"”’»)]').endswith(('؟','?')) for t_ in E[j:j+3]): return False          # 'gha ti kya hai?' (what is the steep path?): a question may use any of these positions
        return j+1>=len(E) or bool(CLAUSE_END.search(E[j])) or PF.core(E[j+1]) in verb_after-ask_after
    def can_partner(E,j): return j>0 and not CLAUSE_END.search(E[j-1]) and PF.core(E[j-1]) not in right|ctx_before|left|ask_before and not (j+1<len(E) and PF.core(E[j+1]) in ask_after)
    if cv:
        seen=collections.Counter()
        for s,a in tr.verse_keys():
            E=etoks(tr.text(s,a))
            for j,t in enumerate(E):
                if PF.core(t)==cv and only_verb(E,j) and can_partner(E,j): seen[PF.core(E[j-1])]+=1
        partners={w for w,n in seen.items() if n>=2}          # twice or more in the 6 236 verses: a compound verb of this translator, not an accident
    for s,a in tr.verse_keys():
        E=etoks(tr.text(s,a)); rec=[[-1,'dep','X'] for _ in E]
        for j,t in enumerate(E):
            c=PF.core(t)
            if not c: continue
            nxt=PF.core(E[j+1]) if j+1<len(E) else ''
            is_gen=c in gen and not CLAUSE_END.search(t) and not (c in L.get('gen_verb',frozenset()) and (nxt in verb_after or nxt in right or not nxt))          # the genitive linker ('ka / ki / ke') joins the possessor to the possessed: a caption never ends on it ('ki' is also the verb 'did': then an auxiliary or the end follows)
            is_ctx=c in ctx_pron and j>0 and PF.core(E[j-1]) in ctx_before and not CLAUSE_END.search(t)          # Urdu 'mein' = 'in' after a noun, 'I' after 'ke / aur / to'
            prevend=j>0 and CLAUSE_END.search(E[j-1])
            if cv and c==cv and can_partner(E,j) and (only_verb(E,j) or PF.core(E[j-1]) in partners): rec[j]=[j-1,'case','ADP']          # the VERB reading: it stays with the word before
            elif c in negb and j>0 and not prevend and not CLAUSE_END.search(t) and j+1<len(E) and nxt not in right: rec[j]=[j-1,'case:gen','ADP']          # Urdu 'nahin' after the word it negates ('kuch shak | nahin', 'pahunch | nahin sakte'): bound to it AND to the verb that follows (unless a conjunction follows: 'nahin | ke')
            elif c in negb and j>0 and not prevend: rec[j]=[j-1,'case','ADP']
            elif is_gen and j>0 and j+1<len(E): rec[j]=[j-1,'case:gen','ADP']          # binds BOTH sides: the possessor before it, the possessed after it
            elif (c in right or (c in pron and not CLAUSE_END.search(t)) or is_gen or is_ctx) and j+1<len(E): rec[j]=[j+1,'cc','CCONJ']
            elif j>0 and (c in left or (c in orph and c not in right) or SS._orphan_hard(tr.language,c)): rec[j]=[j-1,'case','ADP']
        out[f'{s}:{a}']=rec
    return out
def build(tid):
    """language without a parser: rules from the profile (written here); with a parser: dump_inputs -> modal run tools/modal_chunks.py -> convert"""
    import translation as TRN
    if TRN.get(tid).language in STANZA_LANG: dump_inputs(tid); print('next: modal run tools/modal_chunks.py --ids',tid,'; python tools/chunks.py convert',tid); return
    parse,model=rule_parse(tid),'rules:profile'
    os.makedirs(os.path.dirname(path(tid)),exist_ok=True)
    json.dump(dict(id=tid,model=model,text_hash=TRN.text_hash(tid),verses=parse),open(path(tid),'w'),ensure_ascii=False,separators=(',',':'))
    print(f'{tid}: wrote {path(tid)} ({os.path.getsize(path(tid))//1024} KB) model {model}',flush=True)
@functools.lru_cache(maxsize=None)
def _load(tid):
    p=path(tid)
    if not os.path.exists(p): return None
    d=json.load(open(p)); return d
def valid(tid):
    """the stored parse belongs to the current text and has one record per token of every verse"""
    import translation as TRN
    from sahih_split import etoks
    d=_load(tid)
    if d is None or d.get('text_hash')!=TRN.text_hash(tid): return False
    tr=TRN.get(tid); return all(f'{s}:{a}' in d['verses'] and len(d['verses'][f'{s}:{a}'])==len(etoks(tr.text(s,a))) for s,a in tr.verse_keys())
def available(tid):
    import translation as TRN
    return ON and tid!=TRN.DEFAULT and _load(tid) is not None
CLAUSE_END=re.compile(r'[,;:.!?\u2026\u060c\u061b\u061f\u0964\u06d4][\W]*$')          # the token ends a clause or is followed by a comma: what comes next is a parenthesis / appositive ('quiconque, | mâle ou femelle, | fait'), the boundary after it is natural
def _enclitic(rel,up=''): return up!='INTJ' and (rel=='advmod:emph' or rel.split(':')[0]=='discourse')          # an interjection ('oh', 'lo') is a word of its own
def flags_from_parse(rec,E=None,POSTNEG=False):
    """rec = [[head, rel, upos(, 'R')] per token] -> list of M+1 numbers (index c = the boundary before token c): 0 free, 1 soft, 2 strong"""
    M=len(rec); f=[0]*(M+1)
    def bind(a,b,v):
        lo,hi=min(a,b),max(a,b)
        if hi-lo>MAXSPAN: return
        for c in range(lo+1,hi+1): f[c]=max(f[c],v)
    for j,r in enumerate(rec):
        h,rel,up=r[0],r[1],r[2]; wh=len(r)>3 and 'R' in r[3]; ng=len(r)>3 and 'N' in r[3]; base=rel.split(':')[0]
        if h>=M: continue
        if ng and h>=0 and not wh:          # a negation particle belongs to the word it negates, on whichever side that is ('ne | nadeyalis', 'no | cumpli', 'weiss | nicht')
            bind(j,h,2)
            if POSTNEG and j>0 and rec[j-1][2] in ('VERB','AUX') and not (E is not None and j-1<len(E) and CLAUSE_END.search(E[j-1])): bind(j-1,j,2)          # archaic / postverbal negation ('believe not', 'Profane not'): the parser may attach 'not' to the noun that follows, the verb before it still owns it
            elif POSTNEG and j>1 and rec[j-1][2]=='PRON' and rec[j-2][2] in ('VERB','AUX') and not (E is not None and j-2<len(E) and CLAUSE_END.search(E[j-2])): bind(j-2,j,2)          # 'Fear ye not'
            continue
        if rel=='case:gen':          # a genitive linker ('ka / ki / ke'): never a caption boundary before it (the possessor) nor after it (the possessed)
            f[j]=2
            if j+1<M: f[j+1]=2
            continue
        if (up in ('CCONJ','SCONJ') or base in ('cc','mark')) and base!='case':
            # a conjunction / subordinator opens the clause or conjunct that FOLLOWS it: the boundary after it is never a caption boundary; the boundary BEFORE it is the natural one (Urdu 'rakhen | halanke')
            if j+1<M: f[j+1]=max(f[j+1],2)
            continue
        if base=='flat' and (up not in FLAT_OK or rec[h][2] not in FLAT_OK): continue          # a name chain is made of names: 'them Wert thou' (archaic 'wert thou' read as a name) is a parser error, not a phrase
        if base=='advmod' and up=='ADV' and j+1<M and rec[j+1][1].split(':')[0]=='mark' and rec[j+1][0]==h: bind(j,j+1,2)          # 'even | though', 'only | if': the adverb and the subordinator it modifies are one connective
        if base=='advmod' and up=='ADV' and h==j+1 and rec[h][2] in ('ADJ','ADV'): bind(j,h,2)          # a degree adverb right before the adjective / adverb it modifies ('en | güzel', 'daha | büyük', 'more | beautiful') never ends a caption
        if wh and j+1<M: f[j+1]=max(f[j+1],2); continue          # a relative / interrogative pronoun belongs to the clause it introduces ('those who | believe', 'jo | ...').  (Tried SOFT because the Arabic caption often ends on 'alladhi / ma': read worse, Haleem 4 : 7, Yusuf 4 : 7, French 6 : 9)
        if h<0: continue
        if rel in FUNC or base in ('case','aux','cop','det','fixed','flat','clf','goeswith','expl') or rel in FUNC_PLAIN or rel in NEG: bind(j,h,2)
        elif _enclitic(rel,up) and h<j: bind(j,h,2)          # an emphasis / question / topic CLITIC ('da', 'de', 'mi', 'ise', 'bile' of Turkish) attaches to the word on its LEFT: a caption never starts with it
        elif rel in ('nsubj','nsubj:pass') and up=='PRON':
            if abs(j-h)==1: bind(j,h,2)          # 'He | willeth', 'they | said'
            elif h>j and h-j<=MAXSPAN-1 and not (E is not None and j<len(E) and CLAUSE_END.search(E[j])): bind(j,j+1,2)          # 'they | could not see', 'ye | are', and in a verb-final language ('tu | anan ra nemishnasi'): the subject pronoun never ends a caption, whatever stands between it and its verb
        elif rel=='nmod:poss' and up=='PRON' and h>j: bind(j,h,2)          # a possessive PRONOUN ('onlarin | sozleri', 'ego | druga') never ends a caption: the possessed follows
        elif base in ('amod','nummod') and h==j+1 and up in ('ADJ','NUM'): bind(j,h,2)          # an adjective / numeral right before its noun never ends a caption ('righteous | deeds', 'two | men')
        elif rel in SOFT or base in ('amod','nummod'): bind(j,h,1)
    return f
TYPO_MIN=4; TYPO_SHARE=0.7
@functools.lru_cache(maxsize=None)
def typology(tid):
    """(cannot_end, cannot_start) of source `tid`: read from the data file (computed when the file was built: `store_typology`), else computed now from the stored parse"""
    d=_load(tid)
    if d is not None and d.get('typology') and d.get('text_hash')==__import__('translation').text_hash(tid): return frozenset(d['typology']['end']),frozenset(d['typology']['start'])
    return _typology_compute(tid)
def store_typology(tid):
    """compute the typology once and write it into data/chunks/<id>.json (the run time then reads it instead of walking every verse at first use)"""
    r,l=_typology_compute(tid); d=_load(tid); d['typology']=dict(end=sorted(r),start=sorted(l))
    json.dump(d,open(path(tid),'w'),ensure_ascii=False,separators=(',',':')); _load.cache_clear(); typology.cache_clear()
    print(f'{tid}: typology stored ({len(r)} tokens cannot end a caption, {len(l)} cannot start one)')
@functools.lru_cache(maxsize=None)
def _typology_compute(tid):
    """(cannot_end, cannot_start) = the tokens of source `tid` that are function words (a function relation to another token in >= 60 % of their occurrences, >= TYPO_MIN occurrences) and whose head lies to their RIGHT (>= 70 %: articles,
    prepositions, auxiliaries, conjunctions, 'ne', 'que': a caption cannot END on them) or to their LEFT (postpositions, case markers, 'ra', the 'ne' of Hindi, light verbs: a caption cannot START with them).  Read off the parse of the translator's own
    text, so the typology of a language (Persian 'ra' follows its noun) is data, not a list."""
    import translation as TRN
    from sahih_split import etoks
    d=_load(tid)
    if d is None: return frozenset(),frozenset()
    tr=TRN.get(tid); PF=tr.profile; base=getattr(PF,'_b',PF); cnt={}
    for s_,a_ in tr.verse_keys():
        rec=d['verses'].get(f'{s_}:{a_}')
        if rec is None: continue
        E=etoks(tr.text(s_,a_))
        if len(E)!=len(rec): continue
        for j,t in enumerate(E):
            c=base.core(t)
            if not c: continue
            h,rel,up=rec[j][:3]; wh=len(rec[j])>3 and 'R' in rec[j][3]; ng=len(rec[j])>3 and 'N' in rec[j][3]; b=rel.split(':')[0]; x=cnt.setdefault(c,[0,0,0,0])
            if rel=='case:gen': x[3]+=1; x[0]+=1; x[1]+=1          # a genitive linker cannot end AND cannot start a caption
            elif ng and h>=0: x[0 if h>j else 1]+=1
            elif up in ('CCONJ','SCONJ') or wh: x[0]+=1          # a conjunction / relative pronoun opens what follows: a caption cannot END on it
            elif h>=0 and (rel in FUNC or b in ('case','aux','cop','det','mark','cc','fixed','clf','expl') or rel in NEG or (rel=='compound' and up in ('VERB','AUX'))): x[0 if h>j else 1]+=1
            elif _enclitic(rel,up) and 0<=h<j: x[1]+=1          # attaches to the word on its left
            else: x[2]+=1
    right=frozenset(c for c,(r,l,o,g) in cnt.items() if r+l+o>=TYPO_MIN and (r+l)/(r+l+o)>=0.6 and r/(r+l)>=TYPO_SHARE)
    left=frozenset(c for c,(r,l,o,g) in cnt.items() if r+l+o>=TYPO_MIN and (r+l)/(r+l+o)>=0.6 and l/(r+l)>=TYPO_SHARE)
    gens=frozenset(c for c,(r,l,o,g) in cnt.items() if g>=TYPO_MIN and g/max(1,r+l+o-g)>=0.6)
    return right|gens,left|gens
FLAT_OK=frozenset('PROPN NOUN X NUM SYM'.split())
FUNC_UPOS=frozenset('ADP AUX CCONJ SCONJ DET PART PRON INTJ PUNCT'.split())
@functools.lru_cache(maxsize=None)
def func_tokens(s,a,tid):
    """indexes of the tokens of verse (s,a) that the parse tags as function words / pronouns (their affinity to an Arabic word is not evidence of where a caption boundary belongs: the Arabic verb already contains 'and' and 'they')"""
    d=_load(tid)
    if d is None: return frozenset()
    rec=d['verses'].get(f'{s}:{a}') or []
    return frozenset(j for j,r in enumerate(rec) if r[2] in FUNC_UPOS)
@functools.lru_cache(maxsize=None)
def flags(s,a,tid):
    """list of M+1 boundary strengths of verse (s,a) of source `tid`, or None"""
    d=_load(tid)
    if d is None: return None
    rec=d['verses'].get(f'{s}:{a}')
    if rec is None: return None
    import translation as TRN
    from sahih_split import etoks
    return flags_from_parse(rec,etoks(TRN.get(tid).text(s,a)),POSTNEG=(TRN.get(tid).language=='en'))          # postverbal negation ('believe not') is an English (archaic) pattern; elsewhere the negation precedes its verb and a verb before it is a coincidence
def check(ids):
    import translation as TRN
    from sahih_split import etoks
    bad=0
    for tid in ids:
        d=_load(tid)
        if d is None: print(f'FAIL {tid}: no data/chunks file'); bad+=1; continue
        tr=TRN.get(tid); miss=[f'{s}:{a}' for s,a in tr.verse_keys() if f'{s}:{a}' not in d['verses'] or len(d['verses'][f'{s}:{a}'])!=len(etoks(tr.text(s,a)))]
        stale=d.get('text_hash')!=TRN.text_hash(tid)
        if miss or stale: bad+=1; print(f'FAIL {tid}: {len(miss)} verses missing / of another tokenisation {miss[:4]}, text hash {"STALE" if stale else "ok"}')
        else:
            n=sum(len(v) for v in d['verses'].values()); st=sum(flags_from_parse(v).count(2) for v in d['verses'].values()); print(f'ok   {tid:22s} {d["model"]:24s} {n} tokens, {st} strong boundaries ({100*st/n:.0f}%)')
    return bad
if __name__=='__main__':
    os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1'); cmd=sys.argv[1]
    if cmd=='build':
        for t in sys.argv[2:]: build(t)
    elif cmd=='store':
        os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
        for t in sys.argv[2:]: store_typology(t)
    elif cmd=='typology':
        os.environ.setdefault('QURAN_FORCE_UNVERIFIED','1')
        for t in sys.argv[2:]:
            r,l=typology(t); print(f'{t}: cannot END {len(r)}: {sorted(r)[:40]}\n   cannot START {len(l)}: {sorted(l)[:40]}')
    elif cmd=='convert':
        for t in sys.argv[2:]: convert(t)
    elif cmd=='show':
        import translation as TRN
        from sahih_split import etoks
        tid,s,a=sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); E=etoks(TRN.get(tid).text(s,a)); f=flags(s,a,tid); rec=_load(tid)['verses'][f'{s}:{a}']
        print(' '.join((('|' if f[j]==2 else ('.' if f[j]==1 else ' '))+t) for j,t in enumerate(E)))
        print(' '.join(f'{t}/{r[2]}/{r[1]}>{r[0]}' for t,r in zip(E,rec)))
    elif cmd=='check': sys.exit(1 if check(sys.argv[2:] or [i['id'] for i in __import__('translation').available() if i['id']!='sahih_international']) else 0)
