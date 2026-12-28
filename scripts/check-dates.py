#!/usr/bin/env python3
"""Contrôle des dates du site (29/11/2026).

Pour chaque adresse de sitemap.xml : la date lastmod ne doit pas être plus ancienne que la dernière modification RÉELLE
du contenu de la page (titre, description, texte et images du corps, hors menu, bandeaux, pied de page,
scripts et dates de mise à jour), lue dans l'historique git ; aujourd'hui si le contenu a changé sans
être commité.

Pour chaque article du blog (BlogPosting) : dateModified du JSON-LD, article:modified_time et la mention
visible « Mis à jour le … » (« Updated … » en anglais) doivent être identiques, égales à cette même date
(ou à datePublished si l'article n'a pas changé depuis), et jamais dans le futur. Les balises
article:published_time et article:modified_time doivent exister.

Depuis le 02/12/2026 :
  - la date lastmod doit être ÉGALE à la date réelle du contenu (plus de date en avance sur le contenu) ;
  - les données structurées (JSON-LD) comptent dans le contenu, sans leurs dates ni le détail des fiches communes
    (organisation, fondateur, site) : une offre ajoutée dans une page traduite générée change sa date ;
  - la mention « Mis à jour le … » (<p class="updated">) ne compte plus dans le contenu ;
  - toutes les pages du plan du site sont contrôlées, pas seulement les articles : mention visible
    (<p class="updated"><time datetime>) et dateModified du JSON-LD = lastmod, dans la langue de la page.

Usage : python3 scripts/check-dates.py          → affiche les écarts, sort en erreur s'il y en a
        python3 scripts/check-dates.py --fix    → corrige scripts/lastmod.json, sitemap.xml et les articles

Python standard seulement. build-langs.py lit scripts/lastmod.json : les dates corrigées y sont gardées.
"""
import datetime
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = 'https://galac6.io'
TODAY = datetime.date.today().isoformat()
LASTMOD_FILE = os.path.join(ROOT, 'scripts', 'lastmod.json')

MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
        'novembre', 'décembre']
MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October',
          'November', 'December']

SKIP_TAGS = {'script', 'style', 'noscript', 'template', 'footer', 'nav'}
SKIP_IDS = {'g6-intl-banner', 'cookie-banner'}
SKIP_CLASSES = {'navbar-wrapper', 'footer-wrapper', 'lang-notice', 'cookie-banner', 'post-meta', 'updated'}
# Fiches communes à tout le site, hors empreinte des pages (même règle que scripts/build-langs.py)
SHARED_LD = {'Organization', 'Person', 'WebSite'}
VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'source', 'track', 'wbr'}


class Content(HTMLParser):
    """Texte réel d'une page, comme l'empreinte de build-langs.py, sans la ligne de dates des articles."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []  # pile des balises ouvertes : True si la balise (ou un parent) est à ignorer
        self.parts = []
        self.title = ''
        self.desc = ''
        self.in_title = False
        self.in_body = False
        self.in_ld = False
        self.ld = []  # contenu des blocs JSON-LD

    def skipping(self):
        return bool(self.stack) and self.stack[-1]

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'body':
            self.in_body = True
        if tag == 'title':
            self.in_title = True
        if tag == 'meta' and (a.get('name') or '').lower() == 'description':
            self.desc = a.get('content') or ''
        if tag == 'script' and (a.get('type') or '').lower() == 'application/ld+json':
            self.in_ld = True
            self.ld.append('')
        if tag == 'img' and self.in_body and not self.skipping():
            self.parts.append('img:%s|%s' % (a.get('src', ''), norm(a.get('alt'))))
        if tag in VOID:
            return
        skip = self.skipping() or tag in SKIP_TAGS or a.get('id') in SKIP_IDS or \
            bool(SKIP_CLASSES & set((a.get('class') or '').split()))
        self.stack.append(skip)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag == 'title':
            self.in_title = False
        if tag == 'script':
            self.in_ld = False
        if tag in VOID:
            return
        if self.stack:
            self.stack.pop()

    def handle_data(self, data):
        if self.in_ld:
            self.ld[-1] += data
        elif self.in_title:
            self.title += data
        elif self.in_body and not self.skipping():
            self.parts.append(data)


def norm(s):
    return re.sub(r'\s+', ' ', s or '').strip()


def ld_core(x):
    """Données structurées propres à la page, sans les dates ni le détail des fiches communes."""
    if isinstance(x, dict):
        t = x.get('@type')
        if set(t if isinstance(t, list) else [t]) & SHARED_LD:
            return {'@id': x.get('@id')}
        # légende du logo (slogan) : commune à tout le site, pas un contenu de la page
        return {k: ld_core(v) for k, v in x.items() if not k.startswith('date')
                and not (k == 'caption' and str(v).startswith('Galac6'))}
    if isinstance(x, list):
        return [ld_core(v) for v in x]
    return x


def fingerprint(text):
    if text is None:
        return None
    p = Content()
    try:
        p.feed(text)
    except Exception:
        return hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]
    body = norm(' '.join(x for x in p.parts if not x.startswith('img:')))
    imgs = [x for x in p.parts if x.startswith('img:')]
    lds = []
    for block in p.ld:
        try:
            lds.append(json.dumps(ld_core(json.loads(block)), ensure_ascii=False, sort_keys=True))
        except ValueError:
            lds.append(norm(block))
    return hashlib.sha256('\n'.join([norm(p.title), norm(p.desc), body] + imgs + lds).encode('utf-8')).hexdigest()[:16]


def git(*args):
    r = subprocess.run(['git', '-C', ROOT] + list(args), capture_output=True)
    return r.stdout.decode('utf-8', 'replace') if r.returncode == 0 else None


def content_date(rel):
    """Date de la dernière modification réelle du contenu de rel."""
    try:
        current = open(os.path.join(ROOT, rel), encoding='utf-8').read()
    except OSError:
        return None
    log = git('log', '--format=%H %cs', '--', rel) or ''
    commits = [l.split() for l in log.splitlines() if l.strip()]
    if not commits:
        return TODAY  # fichier jamais commité
    fp = fingerprint(current)
    if fp != fingerprint(git('show', '%s:%s' % (commits[0][0], rel))):
        return TODAY  # contenu changé, pas encore commité
    for i, (h, d) in enumerate(commits):
        older = git('show', '%s:%s' % (commits[i + 1][0], rel)) if i + 1 < len(commits) else None
        if older is None or fingerprint(older) != fp:
            return d
    return commits[-1][1]


def redirects_200():
    m = {}
    try:
        for line in open(os.path.join(ROOT, '_redirects'), encoding='utf-8'):
            p = line.split()
            if len(p) >= 3 and not line.startswith('#') and p[2].startswith('200'):
                m[p[0]] = p[1]
    except OSError:
        pass
    return m


def resolve(path, redirects):
    p = redirects.get(path, path)
    cand = [p.lstrip('/') + 'index.html'] if p.endswith('/') else [p.lstrip('/') + '.html', p.lstrip('/') + '/index.html', p.lstrip('/')]
    for c in cand:
        if c and os.path.isfile(os.path.join(ROOT, c)):
            return c
    return None


def fr_date(iso):
    y, m, d = map(int, iso.split('-'))
    return '%d %s %d' % (d, MOIS[m - 1], y)


def en_date(iso):
    y, m, d = map(int, iso.split('-'))
    return '%d %s %d' % (d, MONTHS[m - 1], y)


def parse_fr(s):
    m = re.match(r'(\d{1,2}) (\S+) (\d{4})', s.strip())
    if m and m.group(2) in MOIS:
        return '%s-%02d-%02d' % (m.group(3), MOIS.index(m.group(2)) + 1, int(m.group(1)))
    m = re.match(r'(\d{1,2}) (\S+) (\d{4})', s.strip())
    if m and m.group(2) in MONTHS:
        return '%s-%02d-%02d' % (m.group(3), MONTHS.index(m.group(2)) + 1, int(m.group(1)))
    return None


def check_article(rel, target, fix):
    """Dates d'un article du blog. Renvoie la liste des écarts."""
    path = os.path.join(ROOT, rel)
    s = open(path, encoding='utf-8').read()
    if '"BlogPosting"' not in s:
        return []
    issues = []
    pub = re.search(r'"datePublished":\s*"([^"]+)"', s)
    mod = re.search(r'"dateModified":\s*"([^"]+)"', s)
    meta = re.search(r'<meta property="article:modified_time" content="([^"]+)">', s)
    pm = re.search(r'<div class="post-meta">.*?</div>', s, re.S)
    en = rel.startswith('en/')
    vis = None
    if pm:
        v = re.search(r'(?:Mis à jour le|Updated) ([^·<]+)', pm.group(0))
        vis = parse_fr(v.group(1)) if v else None
    pub = pub.group(1) if pub else None
    have = mod.group(1) if mod else None
    # Date affichée = dernier changement réel du contenu (02/12/2026 : plus de date en avance sur le contenu),
    # jamais avant la publication ni dans le futur.
    want = min(max(x for x in (target, pub) if x), TODAY)
    if not re.search(r'<meta property="article:published_time" content="[^"]+">', s):
        issues.append('%s : balise article:published_time absente' % rel)
    if not meta:
        issues.append('%s : balise article:modified_time absente' % rel)
    if have != want:
        issues.append('%s : dateModified %s, attendu %s' % (rel, have, want))
    if meta and meta.group(1) != want:
        issues.append('%s : article:modified_time %s, attendu %s' % (rel, meta.group(1), want))
    show = want != pub  # mention visible seulement si l'article a changé après sa publication
    if pm and ((vis or None) != (want if show else None)):
        issues.append('%s : mention visible « mis à jour » %s, attendu %s' % (rel, vis, want if show else 'aucune'))
    if fix and issues:
        if mod:
            s = s.replace(mod.group(0), mod.group(0).replace(have, want), 1)
        if meta:
            s = s.replace(meta.group(0), meta.group(0).replace(meta.group(1), want), 1)
        if pm:
            block = pm.group(0)
            label = ('Updated ' + en_date(want)) if en else ('Mis à jour le ' + fr_date(want))
            if re.search(r'(?:Mis à jour le|Updated) [^·<]+?(?= ·|<)', block):
                nb = re.sub(r'(?:Mis à jour le|Updated) [^·<]+?(?= ·|<)', label if show else '', block, count=1)
                nb = re.sub(r' · {1,2}· ', ' · ', nb)
            elif show:
                nb = re.sub(r'((?:Publié le|Published) [^·<]+?)(?= ·|<)', r'\1 · ' + label, block, count=1)
            else:
                nb = block
            s = s.replace(block, nb, 1)
        open(path, 'w', encoding='utf-8').write(s)
    return issues


UPDATED_LABEL = {'fr': 'Mis à jour le ', 'en': 'Updated on ', 'es': 'Actualizado el ', 'it': 'Aggiornato il ',
                 'de': 'Aktualisiert am ', 'pt': 'Atualizado a ', 'nl': 'Bijgewerkt op '}
MONTH_NAMES = {
    'fr': MOIS, 'en': MONTHS,
    'es': ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'],
    'it': ['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre'],
    'de': ['Januar', 'Februar', 'März', 'April', 'Mai', 'Juni', 'Juli', 'August', 'September', 'Oktober', 'November', 'Dezember'],
    'pt': ['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'],
    'nl': ['januari', 'februari', 'maart', 'april', 'mei', 'juni', 'juli', 'augustus', 'september', 'oktober', 'november', 'december'],
}
UPDATED_RE = re.compile(r'(<p class="updated">(?:(?!</p>).)*?<time datetime=")([^"]*)("[^>]*>)([^<]*)(</time>)', re.S)


def updated_text(lang, iso, label=True):
    """« Mis à jour le 2 décembre 2026 » dans la langue de la page (même texte que scripts/build-langs.py)."""
    y, m, d = map(int, iso.split('-'))
    mois = MONTH_NAMES[lang][m - 1]
    date = {'fr': '%s %s %d' % ('1er' if d == 1 else d, mois, y), 'de': '%d. %s %d' % (d, mois, y),
            'es': '%d de %s de %d' % (d, mois, y), 'pt': '%d de %s de %d' % (d, mois, y)}.get(lang, '%d %s %d' % (d, mois, y))
    if not label:
        return date
    lab = "Aggiornato l'" if lang == 'it' and d in (8, 11) else UPDATED_LABEL[lang]
    return lab + date


def check_page(rel, want, fix):
    """Pages hors articles (02/12/2026) : mention visible « Mis à jour le … » et dateModified du JSON-LD = lastmod."""
    path = os.path.join(ROOT, rel)
    s = open(path, encoding='utf-8').read()
    if '"BlogPosting"' in s:
        return []
    m = re.search(r'<html[^>]*\slang="([a-z]{2})', s)
    lang = m.group(1) if m and m.group(1) in UPDATED_LABEL else 'fr'
    issues = []
    for u in UPDATED_RE.finditer(s):
        full = any(w.split()[0] in u.group(4) for w in UPDATED_LABEL.values())
        if u.group(2) != want or norm(u.group(4)) != updated_text(lang, want, full):
            issues.append('%s : mention visible « %s » (%s), attendu %s' % (rel, norm(u.group(4)), u.group(2), want))
    for d in re.findall(r'"dateModified":\s*"([^"]*)"', s):
        if d != want:
            issues.append('%s : dateModified %s, attendu %s' % (rel, d, want))
    if fix and issues:
        def time_tag(u):
            full = any(w.split()[0] in u.group(4) for w in UPDATED_LABEL.values())
            return u.group(1) + want + u.group(3) + updated_text(lang, want, full) + u.group(5)
        s = UPDATED_RE.sub(time_tag, s)
        s = re.sub(r'("dateModified":\s*")[^"]*(")', lambda x: x.group(1) + want + x.group(2), s)
        open(path, 'w', encoding='utf-8').write(s)
    return issues


def main():
    fix = '--fix' in sys.argv[1:]
    sm_path = os.path.join(ROOT, 'sitemap.xml')
    sm = open(sm_path, encoding='utf-8').read()
    try:
        store = json.load(open(LASTMOD_FILE, encoding='utf-8'))
    except Exception:
        store = {}
    redirects = redirects_200()
    issues = []
    cache = {}
    new_sm = sm
    for u in re.findall(r'<url>.*?</url>', sm, re.S):
        loc = re.search(r'<loc>([^<]*)</loc>', u).group(1)
        lm = re.search(r'<lastmod>([^<]*)</lastmod>', u)
        rel = resolve(loc[len(SITE):] or '/', redirects)
        if not rel:
            issues.append('%s : aucun fichier trouvé' % loc)
            continue
        if rel not in cache:
            cache[rel] = content_date(rel)
        have = lm.group(1) if lm else None
        stored = store.get(rel, {}).get('lastmod')
        # Date lastmod = date réelle du contenu (02/12/2026 : ni en retard, ni en avance, ni dans le futur)
        want = min(cache[rel], TODAY)
        if have != want or (stored and stored != want):
            issues.append('%s : lastmod %s (lastmod.json %s), contenu modifié le %s' % (loc, have, stored, want))
            if fix:
                nu = u.replace(lm.group(0), '<lastmod>%s</lastmod>' % want) if lm else \
                    u.replace('</url>', '  <lastmod>%s</lastmod>\n  </url>' % want)
                new_sm = new_sm.replace(u, nu, 1)
                if rel in store:
                    store[rel]['lastmod'] = want
        issues += check_page(rel, want, fix)
    # Articles du blog
    arts = []
    for d in ('blog', 'en/blog'):
        full = os.path.join(ROOT, d)
        if os.path.isdir(full):
            arts += ['%s/%s' % (d, n) for n in sorted(os.listdir(full)) if n.endswith('.html') and n != 'index.html']
    for rel in arts:
        if rel not in cache:
            cache[rel] = content_date(rel)
        if cache[rel]:
            issues += check_article(rel, cache[rel], fix)
    for i in issues:
        print('  ÉCART ' + i)
    if fix and issues:
        open(sm_path, 'w', encoding='utf-8').write(new_sm)
        with open(LASTMOD_FILE, 'w', encoding='utf-8') as f:
            json.dump(dict(sorted(store.items())), f, ensure_ascii=False, indent=1)
            f.write('\n')
        print('Corrigé : %d écart(s). Relancer sans --fix pour vérifier.' % len(issues))
        return 0
    print('Dates : %d écart(s)' % len(issues))
    return 1 if issues else 0


if __name__ == '__main__':
    sys.exit(main())
