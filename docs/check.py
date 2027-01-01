"""Check the docs: links and anchors, pages nobody links to, decisions not carried over,
unknown fact or measurement IDs, and words we no longer use.  Run: python3 docs/check.py"""
import glob, os, re, sys

DOCS = os.path.dirname(os.path.abspath(__file__))
ORIGIN = os.path.join(os.path.dirname(DOCS), 'origin-docs')
os.chdir(DOCS)
pages = sorted(glob.glob('**/*.md', recursive=True))
text = {p: open(p).read() for p in pages}
problems = []

def slug(h):
    h = re.sub(r'[`*_]', '', h.strip().lower())
    h = re.sub(r'[^\w\- ]', '', h)
    return h.replace(' ', '-')

def anchors(path):
    try:
        t = open(path).read()
    except OSError:
        return set()
    t = re.sub(r'```.*?```', '', t, flags=re.S)
    return {slug(h) for h in re.findall(r'^#+ (.+)$', t, re.M)}

linked = set()
for p, t in text.items():
    body = re.sub(r'```.*?```', '', t, flags=re.S)
    for target in re.findall(r'\]\(([^)\s]+)\)', body):
        if target.startswith(('http://', 'https://')):
            continue
        path, _, anchor = target.partition('#')
        full = os.path.normpath(os.path.join(os.path.dirname(p), path)) if path else p
        if os.path.isdir(full):
            full = os.path.join(full, 'README.md')
        linked.add(os.path.relpath(full, DOCS))
        if not os.path.exists(full):
            problems.append(f'broken link   {p} -> {target}')
        elif anchor and full.endswith('.md') and anchor not in anchors(full):
            problems.append(f'broken anchor {p} -> {target}')

for p in pages:
    if p != 'README.md' and p not in linked:
        problems.append(f'unlinked page {p}')

# every decision still in force in the origin index appears in decisions.md
index = open(os.path.join(ORIGIN, 'decisions/README.md')).read()
in_force = index.split('## Replaced')[0]
replaced = index.split('## Replaced')[1].split('## Proposed')[0]
ours = text['decisions.md']
for n in sorted(set(re.findall(r'^\| (\d{4}) \|', in_force, re.M))):
    if not re.search(rf'\[{n}\]\(', ours):
        problems.append(f'decision {n} in force in the origin but missing from decisions.md')
for n in sorted(set(re.findall(r'^\| (\d{4}) \|', replaced, re.M))):
    if n not in ours:
        problems.append(f'replaced decision {n} not mentioned in decisions.md')

facts = set(re.findall(r'^\| (F\d+) \|', text['facts.md'], re.M))
measures = set(re.findall(r'^\| (M\d+) \|', text['not-now.md'], re.M))
avoid = ['jobs service', 'standard job', 'fall back', 'falls back', 'falling back', 'fallback',
         'four services', 'worker node', 'priority class', 'if_gpu_unavailable', 'fell_back',
         'two lanes', 'background lane', 'a task', 'tasks']
for p, t in text.items():
    for f in sorted(set(re.findall(r'\b(F\d+)\b', t)) - facts):
        problems.append(f'unknown fact  {p} {f}')
    for m in sorted(set(re.findall(r'\b(M\d+)\b', t)) - measures):
        problems.append(f'unknown measure {p} {m}')
    if p.startswith('notes/') or p == 'glossary.md':
        continue
    low = t.lower()
    for w in avoid:
        if w in low:
            problems.append(f'avoided word  {p}: "{w}"')

# the job system's placer sees the first 1,000 jobs of one turn, and a guest is a turn (0105)
waiting = re.search(r'^\| limits per guest \|.*?\b([\d,]+) requests waiting\b', text['contracts/settings.md'], re.M)
if not waiting:
    problems.append('contracts/settings.md no longer says how many requests a guest may have waiting (0105)')
elif int(waiting[1].replace(',', '')) > 100:
    problems.append(f'a guest may have {waiting[1]} requests waiting: too many for one turn (0105)')

words = sum(len(t.split()) for t in text.values())
print('\n'.join(problems) or 'no problems')
print(f'{len(pages)} pages, {words} words')
sys.exit(1 if problems else 0)
