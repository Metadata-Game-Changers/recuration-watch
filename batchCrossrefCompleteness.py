#!/usr/bin/env python3
"""Run Crossref Completeness on many journals, members, or organizations at once.

The desktop, batch companion to crossrefCompleteness.html: for a list of targets it
samples works from the Crossref API, transforms each work to the DataCite record shape
(the same crToRecord transform the page uses), and scores the page's reduced catalog
of use cases — the three Crossref-expressible FAIR use cases (Text, Identifiers,
Connections) plus the Extras (Relations, Contributor Types) — with the catalog's jq
queries run VERBATIM under a local `jq`. The numbers match the web page for the same
sample.

The catalog is read straight out of crossrefCompleteness.html (its embedded
<script id="spirals-data"> block), so there is no second copy to keep in sync: when the
page's catalog is regenerated, this tool follows. Point --catalog at another copy of the
page (or a bare JSON catalog) to score a different edition.

Outputs (one tidy summary CSV, plus optional detail):
  batchCrossrefCompleteness__YYYY-MM-DDThh.csv       one row per target x type x era: sample size,
                                             matching total, FAIR Total (Crossref) and every
                                             use case's average (0–1, 4 dp)
  --concepts                                  also <csv stem>_concepts.csv — one row per
                                             target x use case x concept with the matched
                                             count and completeness (the radar values)
  --reports DIR                               also one JSON use-case report per target x era,
                                             in the page's useCaseReport format (the format
                                             the methodology's repositoryUseCaseHistory reads)

Crossref scores are NOT comparable to DataCite scores (reduced catalog, three
approximated concepts — see the page's About tab).

Requires python3 (standard library only) and a `jq` binary on PATH (jq 1.6+; the page runs
the same queries under jq-web). Set CROSSREF_MAILTO (or pass --mailto) to use Crossref's
polite pool — the anonymous pool is rate-limited more aggressively.

Usage:
  python3 batchCrossrefCompleteness.py --issn 1932-6203 --issn 2041-1723
  python3 batchCrossrefCompleteness.py --member 4374 --member 340 --max 500
  python3 batchCrossrefCompleteness.py --file journals.txt --type journal-article --era current
  python3 batchCrossrefCompleteness.py --ror 03yrm5c26 --concepts --reports reports/

Targets: --issn (journal ISSN) / --member (Crossref member id) / --ror (ROR id), each
repeatable, plus --file (one id per line; # comments and trailing text ignored; the kind
is inferred from the form: 1234-5678 → ISSN, digits → member, 9-char ROR → ROR).
Eras use Crossref's Participation Report definition (current = published in the current
calendar year or the two previous; backfile = earlier; all = no date filter).

Rows are flushed as produced; rerunning with the same --csv RESUMES (finished
target x type x era combinations are skipped).
"""

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

CROSSREF_API = 'https://api.crossref.org'
ALL_CROSSREF = 'crossref.all'      # the page's unadvertised whole-of-Crossref sentinel
HERE = Path(__file__).resolve().parent
DEFAULT_CATALOG = HERE / 'crossrefCompleteness.html'

# the page's groups: FAIR feeds the headline total, Extras shows none
FAIR_CODES = ['FAIR_Text', 'FAIR_Identifiers', 'FAIR_Connections']

ISSN_RE = re.compile(r'^\d{4}-\d{3}[\dX]$', re.I)
ROR_RE = re.compile(r'^(?:ror:|(?:https?://)?ror\.org/)?(0[a-hj-km-np-tv-z0-9]{6}\d{2})$', re.I)

rnd = lambda x: '' if x is None else int(x * 10000 + 0.5) / 10000


# ───────────────────────────────── Crossref API ─────────────────────────────────
class Crossref:
    """crFetch's Python twin: polite pool via mailto (when given) + retries with backoff."""

    def __init__(self, mailto):
        self.mailto = mailto or ''
        contact = f'; mailto:{self.mailto}' if self.mailto else ''
        self.ua = f'recuration-watch batchCrossrefCompleteness (https://github.com/Metadata-Game-Changers/recuration-watch{contact})'

    def url(self, path_and_query):
        u = f'{CROSSREF_API}{path_and_query}'
        if self.mailto and 'mailto=' not in u:
            u += ('&' if '?' in u else '?') + f'mailto={urllib.parse.quote(self.mailto)}'
        return u

    def get(self, path_and_query, retries=7, backoff=3):
        """Retries with exponential backoff (3, 6, 12 … s, capped at 90 s). A 429 honors the
        server's Retry-After when present — the anonymous pool rate-limits by IP, so parallel
        runs or a busy network hit it; set CROSSREF_MAILTO to move to the polite pool."""
        url = self.url(path_and_query)
        for attempt in range(retries):
            wait = min(backoff * 2 ** attempt, 90)
            try:
                req = urllib.request.Request(url, headers={'User-Agent': self.ua})
                with urllib.request.urlopen(req, timeout=120) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 429:
                    ra = e.headers.get('Retry-After') if e.headers else None
                    if ra and str(ra).isdigit():
                        wait = max(wait, min(int(ra), 120))
                elif 400 <= e.code < 500 and e.code not in (408,):
                    raise RuntimeError(f'Crossref returned {e.code} for {url}')   # not transient
                err = e
            except Exception as e:
                err = e
            if attempt == retries - 1:
                raise RuntimeError(f'Crossref request failed after {retries} tries: {url} ({err})')
            time.sleep(wait)


# ─────────────────────────── targets (as parseTarget on the page) ───────────────────────────
def parse_target(raw):
    """→ {kind, id, token, filter} or None. token is the page's canonical input form."""
    v = str(raw or '').strip()
    if not v:
        return None
    if v.lower() == ALL_CROSSREF:
        return {'kind': 'all', 'id': '', 'token': ALL_CROSSREF, 'filter': ''}
    if ISSN_RE.match(v):
        return {'kind': 'journal', 'id': v.upper(), 'token': v.upper(), 'filter': f'issn:{v.upper()}'}
    m = re.match(r'^(?:member:)?(\d+)$', v, re.I)
    if m:
        return {'kind': 'member', 'id': m.group(1), 'token': f'member:{m.group(1)}', 'filter': f'member:{m.group(1)}'}
    m = ROR_RE.match(v)
    if m:
        rid = m.group(1).lower()
        return {'kind': 'ror', 'id': rid, 'token': f'ror:{rid}', 'filter': f'ror-id:https://ror.org/{rid}'}
    return None


def era_filter(era):
    """Participation Report eras (keep in sync with the pages' eraFilter)."""
    y = datetime.now().year
    if era == 'current':
        return f'from-pub-date:{y - 2}-01-01'
    if era == 'backfile':
        return f'until-pub-date:{y - 3}-12-31'
    return ''


def target_meta(cr, t):
    """(display name, total DOIs) as fetchTargetMeta on the page; best effort."""
    try:
        if t['kind'] == 'all':
            return 'All of Crossref', None
        if t['kind'] == 'journal':
            m = cr.get(f'/journals/{urllib.parse.quote(t["id"])}').get('message') or {}
            return m.get('title') or t['token'], (m.get('counts') or {}).get('total-dois')
        if t['kind'] == 'member':
            m = cr.get(f'/members/{urllib.parse.quote(t["id"])}').get('message') or {}
            return m.get('primary-name') or t['token'], (m.get('counts') or {}).get('total-dois')
        req = urllib.request.Request(f'https://api.ror.org/v2/organizations/{urllib.parse.quote(t["id"])}',
                                     headers={'User-Agent': cr.ua})
        with urllib.request.urlopen(req, timeout=60) as r:
            j = json.load(r)
        names = j.get('names') or []
        disp = next((n['value'] for n in names if 'ror_display' in (n.get('types') or [])), None)
        return disp or (names[0].get('value') if names else None) or t['token'], None
    except Exception:
        return t['token'], None


# ─────────────────── Crossref work → DataCite-shaped record (port of crToRecord) ───────────────────
# Keep faithful to crossrefCompleteness.html — the catalog's jq queries read this shape verbatim.
CR_SELECT = 'DOI,title,author,editor,translator,chair,funder,license,publisher,container-title,issued,accepted,posted,type,member,abstract,URL,link,relation,reference'
CR_TYPE_MAP = {
    'journal-article': 'JournalArticle', 'proceedings-article': 'ConferencePaper', 'posted-content': 'Preprint',
    'book': 'Book', 'edited-book': 'Book', 'monograph': 'Book', 'reference-book': 'Book', 'book-series': 'Book', 'book-set': 'Book',
    'book-chapter': 'BookChapter', 'book-section': 'BookChapter', 'book-part': 'BookChapter', 'book-track': 'BookChapter',
    'dataset': 'Dataset', 'database': 'Dataset', 'dissertation': 'Dissertation', 'peer-review': 'PeerReview',
    'report': 'Report', 'report-component': 'Report', 'report-series': 'Report', 'standard': 'Standard',
    'journal': 'Journal', 'journal-issue': 'Journal', 'journal-volume': 'Journal',
    'proceedings': 'ConferenceProceeding', 'proceedings-series': 'ConferenceProceeding',
    'reference-entry': 'Text', 'component': 'Other', 'grant': 'Award', 'other': 'Other'
}
CR_REL_MAP = {
    'is-supplement-to': 'IsSupplementTo', 'is-supplemented-by': 'IsSupplementedBy',
    'is-review-of': 'Reviews', 'has-review': 'IsReviewedBy',
    'is-documented-by': 'IsDocumentedBy', 'documents': 'Documents',
    'has-derivation': 'IsSourceOf', 'is-basis-for': 'IsSourceOf',
    'is-derived-from': 'IsDerivedFrom', 'is-based-on': 'IsDerivedFrom',
    'is-part-of': 'IsPartOf', 'has-part': 'HasPart',
    'is-version-of': 'IsVersionOf', 'has-version': 'HasVersion',
    'is-translation-of': 'IsTranslationOf', 'has-translation': 'HasTranslation',
    'is-identical-to': 'IsIdenticalTo', 'continues': 'Continues', 'is-continued-by': 'IsContinuedBy',
    'replaces': 'IsNewVersionOf', 'is-replaced-by': 'IsPreviousVersionOf',
    'requires': 'Requires', 'is-required-by': 'IsRequiredBy',
    'is-variant-form-of': 'IsVariantFormOf', 'is-original-form-of': 'IsOriginalFormOf'
}
_TAG_RE = re.compile(r'<[^>]*>')


def strip_jats(s):
    return re.sub(r'\s+', ' ', _TAG_RE.sub(' ', str(s))).strip()


def _lst(x):
    return x if isinstance(x, list) else []


def _dct(x):
    return x if isinstance(x, dict) else {}


def cr_date_str(x):
    if not isinstance(x, dict):
        return None
    if x.get('date-time'):
        return str(x['date-time'])[:10]
    dp = x.get('date-parts')
    parts = [n for n in dp[0] if n is not None] if isinstance(dp, list) and dp and isinstance(dp[0], list) else []
    if not parts:
        return None
    return '-'.join(str(n) if i == 0 else str(n).zfill(2) for i, n in enumerate(parts))


def _drop_none(d):
    return {k: v for k, v in d.items() if v is not None}


def cr_person(p):
    name = p.get('name') or ' '.join(x for x in [p.get('given'), p.get('family')] if x)
    affs = []
    for a in _lst(p.get('affiliation')):
        if not (isinstance(a, dict) and a.get('name')):
            continue
        ids = [x for x in _lst(a.get('id')) if isinstance(x, dict) and x.get('id')]
        ror = next((x for x in ids if str(x.get('id-type')).upper() == 'ROR'), None)
        use = ror or (ids[0] if ids else None)
        affs.append(_drop_none({'name': a['name'],
                                'affiliationIdentifier': use['id'] if use else None,
                                'affiliationIdentifierScheme': use.get('id-type') if use else None}))
    name_type = 'Personal' if p.get('family') else ('Organizational' if p.get('name') else None)
    return _drop_none({
        'name': name, 'givenName': p.get('given'), 'familyName': p.get('family'), 'nameType': name_type,
        'nameIdentifiers': [{'nameIdentifier': p['ORCID'], 'nameIdentifierScheme': 'ORCID', 'schemeUri': 'https://orcid.org'}] if p.get('ORCID') else [],
        'affiliation': affs})


def cr_grant_parts(w):
    """Crossref GRANT records keep title/description/investigators/funding under project[]."""
    people, funders, titles, descriptions = [], [], [], []
    for p in _lst(w.get('project')):
        if not isinstance(p, dict):
            continue
        for role in ('lead-investigator', 'co-lead-investigator', 'investigator'):
            for i in _lst(p.get(role)):
                if isinstance(i, dict):
                    if not (i.get('family') or i.get('name')):
                        alt = _lst(i.get('alternate-name'))
                        i = dict(i, name=alt[0] if alt else None)
                    people.append(i)
        for f in _lst(p.get('funding')):
            if isinstance(f, dict) and isinstance(f.get('funder'), dict):
                funders.append(dict(f['funder'], award=[str(w['award'])] if w.get('award') else None))
        for t in _lst(p.get('project-title')):
            if isinstance(t, dict) and t.get('title'):
                titles.append(t['title'])
        for d in _lst(p.get('project-description')):
            if isinstance(d, dict) and d.get('description'):
                descriptions.append(d['description'])
    return people, funders, titles, descriptions


def cr_funder(f):
    """Identifier preference: ROR, then the Funder Registry DOI, then any other id."""
    ids = [x for x in _lst(f.get('id')) if isinstance(x, dict) and x.get('id')]
    ror = next((x for x in ids if str(x.get('id-type')).upper() == 'ROR'), None)
    doi_id = f.get('DOI') or next((x['id'] for x in ids if str(x.get('id-type')).upper() == 'DOI'), None)
    doi = (doi_id if re.match(r'^https?://', str(doi_id), re.I) else 'https://doi.org/' + str(doi_id)) if doi_id else None
    other = next((x for x in ids if x is not ror and str(x.get('id-type')).upper() != 'DOI'), None)
    idv = (ror and ror['id']) or doi or (other and other['id'])
    id_type = None
    if idv:
        id_type = 'ROR' if ror else ('Crossref Funder ID' if doi else other.get('id-type'))
    award = _lst(f.get('award'))
    return _drop_none({'funderName': f.get('name') or None, 'funderIdentifier': idv or None,
                       'funderIdentifierType': id_type, 'awardNumber': award[0] if award and award[0] else None})


def cr_to_record(w):
    people, g_funders, g_titles, g_descriptions = cr_grant_parts(w)
    dates = []
    sub = cr_date_str(w.get('accepted') or w.get('posted'))
    if sub:
        dates.append({'date': sub, 'dateType': 'Submitted'})            # ≈ acceptance/posting
    lic = [l for l in _lst(w.get('license')) if isinstance(l, dict) and l.get('URL')]
    avail = cr_date_str(lic[0].get('start')) if lic else None
    if avail:
        dates.append({'date': avail, 'dateType': 'Available'})          # ≈ license start
    related = []
    for key, arr in _dct(w.get('relation')).items():
        rt = CR_REL_MAP.get(key)
        if not rt:
            continue
        for e in _lst(arr):
            if isinstance(e, dict) and e.get('id'):
                related.append(_drop_none({'relatedIdentifier': e['id'],
                                           'relatedIdentifierType': str(e.get('id-type') or '').upper() or None,
                                           'relationType': rt}))
    for ref in _lst(w.get('reference')):
        if isinstance(ref, dict) and ref.get('DOI'):
            related.append({'relatedIdentifier': ref['DOI'], 'relatedIdentifierType': 'DOI', 'relationType': 'References'})
    funding = [cr_funder(f) for f in _lst(w.get('funder')) + g_funders
               if isinstance(f, dict) and (f.get('name') or f.get('DOI') or _lst(f.get('id')))]
    contributors = []
    for key, ct in (('editor', 'Editor'), ('translator', 'Translator'), ('chair', 'Chair')):
        for p in _lst(w.get(key)):
            if isinstance(p, dict) and (p.get('family') or p.get('name')):
                contributors.append(dict(cr_person(p), contributorType=ct))
    formats = list(dict.fromkeys(l.get('content-type') for l in _lst(w.get('link'))
                                 if isinstance(l, dict) and l.get('content-type') and l['content-type'] != 'unspecified'))
    dp = _dct(w.get('issued')).get('date-parts')
    year = dp[0][0] if isinstance(dp, list) and dp and isinstance(dp[0], list) and dp[0] else None
    abstract = strip_jats(w['abstract']) if w.get('abstract') else (strip_jats(g_descriptions[0]) if g_descriptions else '')
    attrs = _drop_none({
        'doi': w.get('DOI'),
        'identifiers': [{'identifier': 'https://doi.org/' + str(w.get('DOI')), 'identifierType': 'DOI'}],
        'titles': [{'title': t} for t in _lst(w.get('title')) + g_titles if t],
        'publisher': {'name': w['publisher']} if w.get('publisher') else None,
        'publicationYear': year if isinstance(year, int) and not isinstance(year, bool) else None,
        'types': _drop_none({'resourceTypeGeneral': CR_TYPE_MAP.get(w.get('type')) or ('Other' if w.get('type') else None),
                             'resourceType': w.get('type')}),
        'url': w.get('URL') or None,
        'descriptions': [{'description': abstract, 'descriptionType': 'Abstract'}] if abstract else [],
        'creators': [cr_person(p) for p in _lst(w.get('author')) + people if isinstance(p, dict) and (p.get('family') or p.get('name'))],
        'contributors': contributors,
        'fundingReferences': funding,
        'rightsList': [{'rightsUri': l['URL']} for l in lic],
        'dates': dates,
        'relatedIdentifiers': related,
        'formats': formats
    })
    return {'id': w.get('DOI'), 'attributes': attrs}


# ───────────────────────────── sampling (as fetchWorks on the page) ─────────────────────────────
def fetch_works(cr, t, cap, random_sample, type_id, era, query):
    """Native sample= draws deduplicated by DOI (cursor paging when everything fits).
    Returns (raw works, matching total, random_used)."""
    filters = ','.join(f for f in [t['filter'], f'type:{type_id}' if type_id else '', era_filter(era)] if f)
    base = '/works?' + (f'filter={urllib.parse.quote(filters)}&' if filters else '') \
                     + (f'query={urllib.parse.quote(query)}&' if query else '')
    peek = cr.get(f'{base}rows=0&facet=type-name:*').get('message') or {}
    total = peek.get('total-results')
    if not isinstance(total, int):
        total = None
    # select= trims each work to the fields the transform reads — but a grant record's project/award
    # are not selectable, so a selection that contains grants is fetched whole (crHasGrants)
    has_grants = (((peek.get('facets') or {}).get('type-name') or {}).get('values') or {}).get('Grant', 0) > 0
    common = base.rstrip('&') if has_grants else f'{base}select={urllib.parse.quote(CR_SELECT)}'
    eff_random = random_sample and not (total is not None and total <= cap)
    if total == 0:
        return [], 0, eff_random
    works, seen, requests, cursor = [], set(), 0, '*'
    while len(works) < cap:
        requests += 1
        if eff_random:
            msg = cr.get(f'{common}&sample={min(100, cap)}').get('message') or {}
        else:
            msg = cr.get(f'{common}&rows={min(1000, cap)}&cursor={urllib.parse.quote(cursor)}').get('message') or {}
        batch = msg.get('items') or []
        added = 0
        for w in batch:
            if isinstance(w, dict) and w.get('DOI') and w['DOI'] not in seen:
                seen.add(w['DOI']); works.append(w); added += 1
        if isinstance(msg.get('total-results'), int):
            total = msg['total-results']
        if eff_random:
            if len(works) >= cap or (total is not None and len(works) >= total) or added == 0 or requests >= 30:
                break
        else:
            cursor = msg.get('next-cursor') or ''
            if not batch or not cursor or requests >= 10:
                break
    return works[:cap], total, eff_random


# ──────────────────────────── catalog (read from the page) ────────────────────────────
def load_catalog(path):
    text = Path(path).read_text(encoding='utf-8')
    if path.suffix.lower() == '.json':
        cat = json.loads(text)
    else:
        m = re.search(r'<script id="spirals-data" type="application/json">(.*?)</script>', text, re.S)
        if not m:
            sys.exit(f'{path}: no <script id="spirals-data"> catalog found')
        cat = json.loads(m.group(1))
    if not (isinstance(cat, list) and cat and all('code' in s and 'items' in s for s in cat)):
        sys.exit(f'{path}: catalog is not a list of use cases')
    return cat


def count_expr(query):
    """The page's countExpr: drop the projection, keep `.data[] | select(…)`."""
    i = query.find('{')
    if i < 0:
        return query
    return re.sub(r'\|\s*$', '', query[:i]).strip()


# ───────────────────────────── scoring (as scoreAllSpirals on the page) ─────────────────────────────
def run_jq(program, data):
    out = subprocess.run(['jq', '-c', program], input=json.dumps(data), capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(out.stderr.strip() or f'jq exited {out.returncode}')
    return json.loads(out.stdout)


def score_all(catalog, records, batch_size=500):
    """byCode: {code: {spiral, items:[{concept, matched, comp, errored}], average, exist, complete, total}}."""
    total = len(records)
    flat = [(s['code'], it['concept'], it['jq_query']) for s in catalog for it in s['items'] if it.get('jq_query')]
    expr_list, expr_index = [], {}
    flat_expr = []
    for _, _, jq_query in flat:
        e = count_expr(jq_query)
        if e not in expr_index:
            expr_index[e] = len(expr_list); expr_list.append(e)
        flat_expr.append(expr_index[e])
    matched = [0] * len(expr_list)
    errored = [False] * len(expr_list)
    program = '{' + ','.join(f'"c{i}":([ {e} ]|length)' for i, e in enumerate(expr_list)) + '}'
    batches = [records[i:i + batch_size] for i in range(0, len(records), batch_size)] or [[]]
    for b in batches:
        data = {'data': b}
        try:
            obj = run_jq(program, data)
        except Exception as e:
            print(f'    combined scoring failed for a batch, falling back to per-query: {e}', file=sys.stderr, flush=True)
            obj = None
        if obj is not None:
            for i in range(len(expr_list)):
                v = obj.get(f'c{i}')
                if isinstance(v, int):
                    matched[i] += v
                else:
                    errored[i] = True
        else:
            for i, e in enumerate(expr_list):
                try:
                    n = run_jq(f'[ {e} ] | length', data)
                    matched[i] += n if isinstance(n, int) else 0
                except Exception:
                    errored[i] = True
    by_code = {}
    for s in catalog:
        items = []
        for (code, concept, _), u in zip(flat, flat_expr):
            if code != s['code']:
                continue
            comp = 0 if errored[u] else (matched[u] / total if total else 0)
            items.append({'concept': concept, 'matched': matched[u], 'comp': min(comp, 1), 'errored': errored[u]})
        items.sort(key=lambda x: x['concept'])
        n = len(items) or 1
        by_code[s['code']] = {
            'spiral': s,
            'items': items,
            'average': sum(i['comp'] for i in items) / n,
            'exist': sum(1 for i in items if i['comp'] > 0),
            'complete': sum(1 for i in items if i['comp'] >= 1),
            'total': total}
    return by_code


def weighted_total(by_code, codes):
    """Concept-count-weighted average of the use cases' averages (the page's weightedTotal)."""
    score = count = 0
    for code in codes:
        e = by_code.get(code)
        if not e:
            continue
        n = len(e['spiral']['items'])
        score += e['average'] * n
        count += n
    return score / count if count else 0


def build_report(catalog, by_code, t, name, analyzed, matching, random_used, query, era, stamp):
    """The page's buildReport: { repository, useCases } as the methodology's history tool reads it."""
    repo_total = matching if matching is not None else analyzed
    sampling = ('random sample' if random_used else 'sequential sample') if repo_total > analyzed else 'all records'
    use_cases = []
    for s in catalog:
        e = by_code.get(s['code'])
        if not e:
            continue
        use_cases.append({
            'code': s['code'], 'title': s['title'], 'dialect': s.get('dialect'), 'description': s.get('description'),
            'records': e['total'], 'average': rnd(e['average']), 'exist': e['exist'], 'complete': e['complete'],
            'items': [{'concept': i['concept'], 'completeness': None if i['errored'] else rnd(i['comp'])} for i in e['items']]})
    return {
        'repository': {
            'id': t['token'], 'name': name or t['token'], 'dateTime': stamp,
            'records': analyzed, 'totalInRepository': repo_total, 'sampling': sampling,
            'query': query or '', 'era': era or 'all', 'registry': 'Crossref',
            'fairTotal': rnd(weighted_total(by_code, FAIR_CODES))},
        'useCases': use_cases}


# ───────────────────────────────────── main ─────────────────────────────────────
def main():
    ap = argparse.ArgumentParser(description='Batch Crossref Completeness for journals, members, and organizations.')
    ap.add_argument('--issn', action='append', default=[], help='journal ISSN (repeatable)')
    ap.add_argument('--member', action='append', default=[], help='Crossref member id (repeatable)')
    ap.add_argument('--ror', action='append', default=[], help='organization ROR id (repeatable)')
    ap.add_argument('--file', default='', help='text file of targets, one per line (# comments allowed)')
    ap.add_argument('--type', default='', help='Crossref work type filter (e.g. journal-article)')
    ap.add_argument('--era', action='append', default=[], choices=['all', 'current', 'backfile'],
                    help='Participation Report era (repeatable; default all)')
    ap.add_argument('--query', default='', help='free-text query filter')
    ap.add_argument('--max', type=int, default=200, help='works sampled per target (default 200, max 10000)')
    ap.add_argument('--sequential', dest='random', action='store_false', help='most-recent works instead of a random sample')
    ap.add_argument('--csv', default='', help='summary CSV (default batchCrossrefCompleteness__<stamp>.csv)')
    ap.add_argument('--concepts', action='store_true', help='also write <csv stem>_concepts.csv (one row per concept)')
    ap.add_argument('--reports', default='', help='also write one JSON use-case report per target x era into this directory')
    ap.add_argument('--catalog', default=str(DEFAULT_CATALOG),
                    help='crossrefCompleteness.html (or a JSON catalog) to read the use cases from')
    ap.add_argument('--mailto', default=os.environ.get('CROSSREF_MAILTO', ''),
                    help='contact email for the Crossref polite pool (default: $CROSSREF_MAILTO)')
    args = ap.parse_args()

    if not shutil.which('jq'):
        sys.exit('jq not found on PATH — install jq (https://jqlang.github.io/jq/) to run the catalog queries')
    cap = max(1, min(10000, args.max))
    catalog = load_catalog(Path(args.catalog))
    codes = [s['code'] for s in catalog]
    cr = Crossref(args.mailto)
    if not args.mailto:
        print('Note: no CROSSREF_MAILTO / --mailto — using the anonymous Crossref pool (slower, rate-limited)', flush=True)

    raws = list(args.issn) + [f'member:{m}' for m in args.member] + [f'ror:{r}' for r in args.ror]
    if args.file:
        for line in Path(args.file).read_text(encoding='utf-8').splitlines():
            line = line.split('#')[0].strip()
            if line:
                raws.append(line.split()[0])
    targets, bad = [], []
    for raw in raws:
        t = parse_target(raw)
        (targets if t else bad).append(t or raw)
    if bad:
        ap.error(f'not a journal ISSN, member id, or ROR id: {", ".join(bad)}')
    targets = list({t['token']: t for t in targets}.values())
    if not targets:
        ap.error('nothing to score — give a target (--issn / --member / --ror / --file)')
    eras = args.era or ['all']

    headers = ['Target', 'Target_Name', 'Kind', 'Type', 'Era', 'Query', 'Sample_N', 'Matching', 'Sampling',
               'FAIR_Total_Crossref'] + codes + ['Run_Date']
    stamp = datetime.now().strftime('%Y-%m-%dT%H')
    out = Path(args.csv) if args.csv else Path(f'batchCrossrefCompleteness__{stamp}.csv')
    done, mode = set(), 'w'
    if out.exists() and out.stat().st_size:
        with open(out, newline='', encoding='utf-8') as fh:
            r = csv.reader(fh)
            if next(r, None) != headers:
                sys.exit(f'{out} exists with a different column layout — move it aside or pass a fresh --csv')
            for row in r:
                if row:
                    done.add((row[0], row[3], row[4], row[5]))   # Target, Type, Era, Query
        mode = 'a'
        print(f'Resuming into {out}: {len(done)} target × filter combinations already present', flush=True)
    fh = open(out, mode, newline='', encoding='utf-8')
    w = csv.writer(fh)
    if mode == 'w':
        w.writerow(headers); fh.flush()

    cfh = cw = None
    if args.concepts:
        cpath = out.with_name(out.stem + '_concepts.csv')
        cmode = 'a' if (mode == 'a' and cpath.exists()) else 'w'
        cfh = open(cpath, cmode, newline='', encoding='utf-8')
        cw = csv.writer(cfh)
        if cmode == 'w':
            cw.writerow(['Target', 'Target_Name', 'Type', 'Era', 'Query', 'Sample_N',
                         'UseCase', 'Concept', 'Matched', 'Completeness', 'Run_Date']); cfh.flush()
    if args.reports:
        Path(args.reports).mkdir(parents=True, exist_ok=True)

    run_date = datetime.now().strftime('%Y-%m-%d')
    written = 0
    for i, t in enumerate(targets, 1):
        name = None
        for era in eras:
            tag = f'{datetime.now():%H:%M:%S} [{i}/{len(targets)}] {t["token"]} · {era}'
            if (t['token'], args.type, era, args.query) in done:
                print(f'{tag}: already in CSV — skipped', flush=True)
                continue
            try:
                works, matching, random_used = fetch_works(cr, t, cap, args.random, args.type, era, args.query)
                if name is None:
                    name, _ = target_meta(cr, t)
            except Exception as e:
                print(f'{tag}: FAILED — {e}', flush=True)
                continue
            if not works:
                print(f'{tag}: no matching works — skipped', flush=True)
                continue
            records = [cr_to_record(wk) for wk in works]
            by_code = score_all(catalog, records)
            fair = weighted_total(by_code, FAIR_CODES)
            n = len(records)
            repo_total = matching if matching is not None else n
            sampling = ('random sample' if random_used else 'sequential sample') if repo_total > n else 'all records'
            w.writerow([t['token'], name or t['token'], t['kind'], args.type, era, args.query, n,
                        matching if matching is not None else '', sampling, rnd(fair)]
                       + [rnd(by_code[c]['average']) for c in codes] + [run_date])
            fh.flush()
            if cw:
                for c in codes:
                    for it in by_code[c]['items']:
                        cw.writerow([t['token'], name or t['token'], args.type, era, args.query, n,
                                     c, it['concept'], it['matched'], '' if it['errored'] else rnd(it['comp']), run_date])
                cfh.flush()
            if args.reports:
                safe = re.sub(r'[^A-Za-z0-9._-]', '_', t['token'])
                suffix = '' if era == 'all' else f'_{era}'
                rep = build_report(catalog, by_code, t, name, n, matching, random_used, args.query, era, stamp)
                (Path(args.reports) / f'{safe}{suffix}_useCaseReport__{stamp}.json').write_text(
                    json.dumps(rep, indent=2, ensure_ascii=False), encoding='utf-8')
            written += 1
            errs = sum(1 for c in codes for it in by_code[c]['items'] if it['errored'])
            print(f'{tag}: {n} of {repo_total:,} · FAIR {fair:.0%} · '
                  + ' · '.join(f'{c.split("_")[-1]} {by_code[c]["average"]:.0%}' for c in FAIR_CODES)
                  + (f' · {errs} concept{"s" if errs != 1 else ""} errored' if errs else ''), flush=True)

    fh.close()
    if cfh:
        cfh.close()
    if not written and not done:
        sys.exit('no rows produced')
    print(f'Wrote {out} ({written} new row{"" if written == 1 else "s"}'
          + (f', {len(done)} carried over' if done else '') + ')', flush=True)


if __name__ == '__main__':
    main()
