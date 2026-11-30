"""Generate a static journal site from data/ (journal-specific settings: site.json).

  site.json            journal name, ISSN, URLs, navigation, home-page text, theme
  data/articles.json   issues + articles (source of truth; PDFs live in docs/pdf/)
  data/pages/*.html    fixed pages (first line: <!-- title: ... -->), listed in site.json "pages"
  data/editorial.json  editorial board (optional)

Outputs
  docs/                 the journal site, served at github_url + github_base (GitHub Pages, branch main, /docs)
  ../<redirect_dir>/    redirect-only site for the legacy domain (separate repository, custom domain
                        legacy_domain): old OJS URLs and every page path -> the same page on GitHub Pages

Run:  python -I tools/build.py      then preview:  python -m http.server -d docs 8000
"""
import html, json, re, shutil, sys
from pathlib import Path

WEB = Path(__file__).resolve().parent.parent
DATA, DOCS = WEB / "data", WEB / "docs"
ASSETS = WEB / "assets"
CFG = json.loads((WEB / "site.json").read_text(encoding="utf-8"))

# --- where the site is served ---------------------------------------------------
#   organization site (repo "<org>.github.io") -> github_url "https://<org>.github.io", github_base ""
#   project site      (repo "<name>")          -> github_url "https://<org>.github.io", github_base "/<name>"
GITHUB_URL = CFG["github_url"]
GITHUB_BASE = CFG.get("github_base", "")
# Legacy domain kept only to redirect old links; null once the domain is retired
# (then also delete the redirect repository).
LEGACY_DOMAIN = CFG.get("legacy_domain")
REDIRECT_OUT = WEB.parent / CFG.get("redirect_dir", "redirect")

SITE_URL = GITHUB_URL       # canonical origin
BASE = GITHUB_BASE          # path prefix of every link
JOURNAL = CFG["title"]
ABBR = CFG["abbrev"]
ISSNS = CFG["issn"]                 # [["Print", "2185-2839"], ["Online", "2185-2847"]]
PUBLISHER = CFG["publisher"]
ADDRESS = CFG["address"]
OJS = CFG["ojs_path"]               # legacy OJS base path (redirected by the legacy-domain site)
MONTH = {int(k): v for k, v in CFG["months"].items()}
NAV = [tuple(x) for x in CFG["nav"]]
ISSN_STR = " · ".join(f"ISSN {n} ({t})" for t, n in ISSNS)

sys.stdout.reconfigure(encoding="utf-8")
esc = lambda s: html.escape(str(s), quote=True)
written = []      # pages listed in the sitemap
all_pages = []    # every page path of the main site (mirrored by the redirect site)


def u(path):
    return BASE + path


def write(path, content, sitemap=True, root=None):
    """path is a site path like /about/ or /404.html"""
    f = (root or DOCS) / (path.lstrip("/") + ("index.html" if path.endswith("/") else ""))
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(content, encoding="utf-8")
    if root is None:
        all_pages.append(path)
        if sitemap:
            written.append(path)


# --- data helpers -------------------------------------------------------------
def load():
    data = json.loads((DATA / "articles.json").read_text(encoding="utf-8"))
    issues = data["issues"]  # newest first
    for iss in issues:
        iss["key"] = f"vol{iss['volume']}/no{iss['number']}"
        iss["url"] = f"/vol{iss['volume']}/no{iss['number']}/"
        iss["label"] = f"Vol. {iss['volume']}, No. {iss['number']} ({MONTH.get(iss['number'], '')} {iss['year']})"
        for a in iss["articles"]:
            a["url"] = f"/articles/{a['id']}/"
            a["pdf_url"] = f"/pdf/{a['pdf']}" if a.get("pdf") else None
            a["issue"] = iss
    return issues


def pages_str(a):
    f, l = a.get("first_page"), a.get("last_page")
    if not f:
        return ""
    return f"p. {f}" if f == l or not l else f"pp. {f}–{l}"


def authors_str(a):
    names = [x["name"] for x in a["authors"]]
    return names[0] if len(names) < 2 else ", ".join(names[:-1]) + " and " + names[-1]


def sections(articles):
    out = []
    for a in articles:
        if not out or out[-1][0] != a["section"]:
            out.append((a["section"], []))
        out[-1][1].append(a)
    return out


# --- layout -------------------------------------------------------------------
def layout(title, body, path, head="", description=""):
    nav = "".join(
        f'<a href="{u(p)}"{" aria-current=page" if (p == path or (p != "/" and path.startswith(p))) else ""}>{n}</a>'
        for n, p in NAV)
    full_title = f"{esc(title)} | {ABBR}" if title else JOURNAL
    desc = f'<meta name="description" content="{esc(description)}">' if description else ""
    logo = CFG["logo"]
    theme = CFG.get("theme")
    theme_css = ""
    if theme:  # override CSS color tokens (light / dark)
        light = "".join(f"--{k}:{v};" for k, v in theme.get("light", {}).items())
        dark = "".join(f"--{k}:{v};" for k, v in theme.get("dark", {}).items())
        theme_css = (f"<style>:root{{{light}}}@media (prefers-color-scheme: dark)"
                     f"{{:root:not([data-theme=\"light\"]){{{dark}}}}}</style>")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{full_title}</title>
{desc}
<link rel="canonical" href="{SITE_URL}{path}">
<link rel="stylesheet" href="{u('/assets/style.css')}">
<link rel="icon" href="{u('/assets/favicon.png')}">
{theme_css}
{head}
</head>
<body>
<header class="site-header">
  <div class="wrap header-inner">
    <a class="brand" href="{u('/')}"><img src="{u('/assets/' + logo['file'])}" alt="{ABBR}" width="{logo['width']}" height="{logo['height']}"><span>{JOURNAL}</span></a>
    <nav class="nav">{nav}</nav>
  </div>
</header>
<main class="wrap">
{body}
</main>
<footer class="site-footer">
  <div class="wrap">
    <p><strong>{JOURNAL}</strong> · {ISSN_STR}</p>
    <p>Published by {PUBLISHER}, {ADDRESS}.</p>
  </div>
</footer>
</body>
</html>
"""


def toc(iss, heading_level=2):
    h = f"h{heading_level}"
    out = []
    for sec, arts in sections(iss["articles"]):
        out.append(f'<{h} class="section-title">{esc(sec)}</{h}>\n<ol class="toc">')
        for a in arts:
            pdf = f' <a class="pdf" href="{u(a["pdf_url"])}">PDF</a>' if a["pdf_url"] else ""
            out.append(f'<li><a class="t" href="{u(a["url"])}">{esc(a["title"])}</a>'
                       f'<div class="meta"><span class="au">{esc(authors_str(a))}</span>'
                       f'<span class="pp">{pages_str(a)}</span>{pdf}</div></li>')
        out.append("</ol>")
    return "\n".join(out)


# --- pages --------------------------------------------------------------------
def page_home(issues):
    cur = issues[0]
    h = CFG["home"]
    cover = h.get("cover")
    cover_img = (f'<img class="cover" src="{u("/assets/" + cover["file"])}" alt="{ABBR} cover" '
                 f'width="{cover["width"]}" height="{cover["height"]}">') if cover else ""
    facts = ISSN_STR + (" · " + h["facts_extra"] if h.get("facts_extra") else "")
    buttons = " ".join(f'<a class="button{" ghost" if i else ""}" href="{u(p)}">{esc(lbl)}</a>'
                       for i, (lbl, p) in enumerate(h.get("buttons", [])))
    body = f"""
<section class="hero">
  {cover_img}
  <div>
    <h1>{JOURNAL}</h1>
    <p>{h['intro']}</p>
    <p class="facts">{facts}</p>
    <p>{buttons}</p>
  </div>
</section>
<h2 class="issue-heading">Current Issue: <a href="{u(cur['url'])}">{esc(cur['label'])}</a></h2>
{toc(cur, 3)}
"""
    write("/", layout("", body, "/", description=h["description"]))
    stub("/current/", cur["url"], sitemap=False)


def page_archive(issues):
    years = {}
    for iss in issues:
        years.setdefault(iss["volume"], []).append(iss)
    rows = []
    for vol, lst in years.items():
        links = " ".join(f'<a href="{u(i["url"])}">No. {i["number"]} <small>({MONTH.get(i["number"], "")} {i["year"]}, {len(i["articles"])} articles)</small></a>'
                         for i in sorted(lst, key=lambda i: i["number"]))
        rows.append(f'<li><span class="vol">Vol. {vol} ({lst[0]["year"]})</span><span class="nos">{links}</span></li>')
    body = f'<h1>Archives</h1>\n<ul class="archive">{"".join(rows)}</ul>'
    write("/issues/", layout("Archives", body, "/issues/"))


def page_issue(iss, issues):
    i = issues.index(iss)
    newer = issues[i - 1] if i > 0 else None
    older = issues[i + 1] if i + 1 < len(issues) else None
    pn = '<nav class="pager">'
    pn += f'<a href="{u(older["url"])}">← {esc(older["label"])}</a>' if older else "<span></span>"
    pn += f'<a href="{u(newer["url"])}">{esc(newer["label"])} →</a>' if newer else "<span></span>"
    pn += "</nav>"
    body = f"""<p class="crumbs"><a href="{u('/issues/')}">Archives</a> / Vol. {iss['volume']}</p>
<h1>{esc(iss['label'])}</h1>
<p class="muted">Published {iss['date']}</p>
{toc(iss)}
{pn}"""
    write(iss["url"], layout(iss["label"], body, iss["url"]))


def page_article(a):
    iss = a["issue"]
    abs_url = SITE_URL + u(a["url"])
    pdf_abs = SITE_URL + u(a["pdf_url"]) if a["pdf_url"] else ""
    m = [("citation_title", a["title"])]
    for au in a["authors"]:
        m.append(("citation_author", au["name"]))
        if au.get("affiliation"):
            m.append(("citation_author_institution", au["affiliation"]))
    m += [("citation_publication_date", iss["date"].replace("-", "/")),
          ("citation_journal_title", JOURNAL), ("citation_journal_abbrev", ABBR)] + [("citation_issn", n) for _, n in ISSNS] + [
          ("citation_publisher", PUBLISHER),
          ("citation_volume", iss["volume"]), ("citation_issue", iss["number"])]
    if a.get("first_page"):
        m.append(("citation_firstpage", a["first_page"]))
    if a.get("last_page"):
        m.append(("citation_lastpage", a["last_page"]))
    if a.get("doi"):
        m.append(("citation_doi", a["doi"]))
    if a["keywords"]:
        m.append(("citation_keywords", "; ".join(a["keywords"])))
    m.append(("citation_abstract_html_url", abs_url))
    if pdf_abs:
        m.append(("citation_pdf_url", pdf_abs))
    m.append(("citation_language", "en"))
    head = "\n".join(f'<meta name="{k}" content="{esc(v)}">' for k, v in m)
    head += (f'\n<meta property="og:title" content="{esc(a["title"])}">'
             f'\n<meta property="og:type" content="article">\n<meta property="og:url" content="{abs_url}">')

    auth = "".join(
        f'<li><span class="name">{esc(x["name"])}</span>'
        + (f'<span class="aff">{esc(x["affiliation"])}</span>' if x.get("affiliation") else "") + "</li>"
        for x in a["authors"])
    kw = ("<h2>Keywords</h2><p class=\"kw\">" + "".join(f"<span>{esc(k)}</span>" for k in a["keywords"]) + "</p>") if a["keywords"] else ""
    abstract = f"<h2>Abstract</h2>\n<div class=\"abstract\">{a['abstract']}</div>" if a["abstract"] else ""
    cite = f'{esc(authors_str(a))}, "{esc(a["title"])}," <i>{JOURNAL}</i>, vol. {iss["volume"]}, no. {iss["number"]}, {pages_str(a)}, {iss["year"]}.'
    if a.get("doi"):
        cite += f' doi: {esc(a["doi"])}'
    bib_pages = f'{a["first_page"]}--{a["last_page"]}' if a.get("first_page") and a.get("last_page") != a.get("first_page") else str(a.get("first_page") or "")
    bib = (f"@article{{ijnc.{a['id']},\n  author  = {{{' and '.join(x['name'] for x in a['authors'])}}},\n"
           f"  title   = {{{a['title']}}},\n  journal = {{{JOURNAL}}},\n  volume  = {{{iss['volume']}}},\n"
           f"  number  = {{{iss['number']}}},\n  pages   = {{{bib_pages}}},\n  year    = {{{iss['year']}}},\n"
           + (f"  doi     = {{{a['doi']}}},\n" if a.get("doi") else "")
           + f"  url     = {{{abs_url}}}\n}}")
    links = ""
    if a["pdf_url"]:
        links += f'<a class="button" href="{u(a["pdf_url"])}">Download PDF</a>'
    if a.get("doi"):
        links += f' <a class="button ghost" href="https://doi.org/{esc(a["doi"])}">DOI: {esc(a["doi"])}</a>'
    body = f"""<p class="crumbs"><a href="{u('/issues/')}">Archives</a> / <a href="{u(iss['url'])}">{esc(iss['label'])}</a></p>
<article class="article">
<p class="section-label">{esc(a['section'])}</p>
<h1>{esc(a['title'])}</h1>
<ul class="authors">{auth}</ul>
<p class="where"><i>{JOURNAL}</i>, Vol. {iss['volume']}, No. {iss['number']}, {pages_str(a)}, {MONTH.get(iss['number'], '')} {iss['year']}</p>
<p class="actions">{links}</p>
{abstract}
{kw}
<h2>How to Cite</h2>
<p class="cite">{cite}</p>
<details><summary>BibTeX</summary><pre>{esc(bib)}</pre></details>
</article>"""
    plain_abs = re.sub(r"<[^>]+>", " ", a["abstract"])
    write(a["url"], layout(a["title"], body, a["url"], head=head, description=re.sub(r"\s+", " ", plain_abs).strip()[:300]))


def page_fixed(name, path):
    src = (DATA / "pages" / f"{name}.html").read_text(encoding="utf-8")
    mt = re.match(r"<!--\s*title:\s*(.*?)\s*-->", src)
    title = mt.group(1) if mt else name.title()
    content = src[mt.end():] if mt else src
    write(path, layout(title, f"<h1>{esc(title)}</h1>\n" + content.replace("{{base}}", BASE), path))


def page_editorial():
    f = DATA / "editorial.json"
    if not f.exists():
        return page_fixed("editorial-team", "/editorial-team/")
    groups = json.loads(f.read_text(encoding="utf-8"))
    out = ["<h1>Editorial Team</h1>"]
    for g in groups:
        out.append(f'<h2>{esc(g["title"])}</h2><ul class="board">')
        for p in g["members"]:
            aff = f'<span class="aff">{esc(p["affiliation"])}</span>' if p.get("affiliation") else ""
            out.append(f'<li><span class="name">{esc(p["name"])}</span>{aff}</li>')
        out.append("</ul>")
    write("/editorial-team/", layout("Editorial Team", "\n".join(out), "/editorial-team/"))


def page_search(issues):
    idx = [{"u": a["url"], "t": a["title"], "a": authors_str(a), "k": "; ".join(a["keywords"]),
            "i": f'Vol. {i["volume"]}, No. {i["number"]} ({i["year"]})'}
           for i in issues for a in i["articles"]]
    (DOCS / "search").mkdir(parents=True, exist_ok=True)
    (DOCS / "search" / "index.json").write_text(json.dumps(idx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    body = f"""<h1>Search</h1>
<p class="muted">Search titles, authors and keywords of all {len(idx)} articles.</p>
<input id="q" class="search" type="search" placeholder="e.g. GPU, routing, Nakano" autofocus>
<p id="count" class="muted"></p>
<ol id="results" class="toc"></ol>
<script>
(function () {{
  var base = {json.dumps(BASE)}, data = [], q = document.getElementById('q');
  var res = document.getElementById('results'), cnt = document.getElementById('count');
  function esc(s) {{ return s.replace(/[&<>"]/g, function (c) {{ return {{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}}[c]; }}); }}
  function run() {{
    var terms = q.value.toLowerCase().split(/\\s+/).filter(Boolean);
    if (!terms.length) {{ res.innerHTML = ''; cnt.textContent = ''; return; }}
    var hits = data.filter(function (d) {{
      var s = (d.t + ' ' + d.a + ' ' + d.k).toLowerCase();
      return terms.every(function (t) {{ return s.indexOf(t) >= 0; }});
    }});
    cnt.textContent = hits.length + ' result' + (hits.length === 1 ? '' : 's');
    res.innerHTML = hits.slice(0, 200).map(function (d) {{
      return '<li><a class="t" href="' + base + d.u + '">' + esc(d.t) + '</a><div class="meta"><span class="au">' +
        esc(d.a) + '</span><span class="pp">' + esc(d.i) + '</span></div></li>';
    }}).join('');
  }}
  fetch(base + '/search/index.json').then(function (r) {{ return r.json(); }}).then(function (d) {{
    data = d; var p = new URLSearchParams(location.search).get('q'); if (p) q.value = p; run();
  }});
  q.addEventListener('input', run);
}})();
</script>"""
    write("/search/", layout("Search", body, "/search/"))


# --- redirects --------------------------------------------------------------------
def stub(path, target, sitemap=False, root=None):
    """Redirect page at `path`. `target` is a site path (main site) or an absolute URL."""
    absolute = target.startswith("http")
    t = esc(target if absolute else u(target))
    canonical = t if absolute else f"{SITE_URL}{t}"
    write(path, f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>Moved</title>
<meta name="robots" content="noindex">
<link rel="canonical" href="{canonical}">
<meta http-equiv="refresh" content="0; url={t}">
</head><body><p>This page has moved to <a href="{t}">{canonical}</a>.</p></body></html>
""", sitemap=sitemap, root=root)


def legacy_paths(issues):
    """Old OJS URL paths -> site paths of the new site."""
    m = {}
    for iss in issues:
        m[f"{OJS}/issue/view/{iss['ojs_issue_id']}/"] = iss["url"]
        m[f"{OJS}/issue/view/{iss['ojs_issue_id']}/showToc/"] = iss["url"]
        for a in iss["articles"]:
            for aid in [a["ojs_id"]] + a.get("ojs_alias_ids", []):
                m[f"{OJS}/article/view/{aid}/"] = a["url"]
                m[f"{OJS}/article/viewArticle/{aid}/"] = a["url"]
                gid = a.get("ojs_galley_id")
                if gid and a["pdf_url"]:
                    for op in ("view", "download", "viewFile", "viewDownloadInterstitial"):
                        m[f"{OJS}/article/{op}/{aid}/{gid}/"] = a["pdf_url"]
    m.update({"/index.php/": "/", f"{OJS}/": "/", f"{OJS}/index/": "/", "/index.php/index/": "/",
              f"{OJS}/issue/archive/": "/issues/", f"{OJS}/issue/current/": issues[0]["url"],
              f"{OJS}/search/": "/search/"})
    for old, new in CFG.get("legacy_pages", {}).items():   # e.g. "about/editorialTeam": "/editorial-team/"
        m[f"{OJS}/{old}/"] = new
    return m


def page_404():
    body = f"""<h1>Page not found</h1>
<p>The page you requested does not exist. Please use the <a href="{u('/issues/')}">archives</a> or <a href="{u('/search/')}">search</a>.</p>"""
    write("/404.html", layout("Page not found", body, "/404.html"), sitemap=False)


def build_redirect_site(issues):
    """Redirect-only site for the legacy domain: every old OJS URL and every page path of the
    new site -> the same page on GitHub Pages."""
    if not LEGACY_DOMAIN:
        return 0
    out = REDIRECT_OUT
    out.mkdir(parents=True, exist_ok=True)
    for p in out.iterdir():  # keep the repository itself
        if p.name in (".git",):
            continue
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    dest = lambda path: GITHUB_URL + BASE + path
    paths = {p: p for p in all_pages if p.endswith("/")}
    legacy = legacy_paths(issues)
    paths.update(legacy)
    for p, t in paths.items():
        stub(p, dest(t), root=out)
    # anything else (other OJS URL variants, /ojs/ prefix, query-string URLs, PDFs): resolve in JS
    amap, gmap, imap = {}, {}, {}
    for iss in issues:
        imap[iss["ojs_issue_id"]] = iss["url"]
        for a in iss["articles"]:
            for aid in [a["ojs_id"]] + a.get("ojs_alias_ids", []):
                amap[aid] = a["url"]
            if a.get("ojs_galley_id") and a["pdf_url"]:
                gmap[a["ojs_galley_id"]] = a["pdf_url"]
    js_maps = json.dumps({"a": amap, "g": gmap, "i": imap, "cur": issues[0]["url"],
                          "f": CFG.get("legacy_pages", {})}, separators=(",", ":"))
    (out / "404.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">
<title>{JOURNAL}</title></head>
<body><p>The {JOURNAL} website has moved to <a id="to" href="{dest('/')}">{dest('/')}</a>.</p>
<script>
(function () {{
  var M = {js_maps}, dest = {json.dumps(GITHUB_URL + BASE)};
  var p = location.pathname.replace(/^\\/ojs/, '').replace(/\\/+$/, '');
  var q = new URLSearchParams(location.search), t = null, m;
  if ((m = p.match(/\\/article\\/(?:view|download|viewFile|viewDownloadInterstitial)\\/(\\d+)\\/(\\d+)/)) && M.g[m[2]]) t = M.g[m[2]];
  else if ((m = p.match(/\\/article\\/(?:view|viewArticle|download|viewFile)\\/(\\d+)/)) && M.a[m[1]]) t = M.a[m[1]];
  else if ((m = p.match(/\\/issue\\/view\\/(\\d+)/)) && M.i[m[1]]) t = M.i[m[1]];
  else if (/\\/issue\\/current/.test(p)) t = M.cur;
  else if (/\\/issue\\/archive/.test(p)) t = '/issues/';
  else if ((m = Object.keys(M.f).sort(function (x, y) {{ return y.length - x.length; }})
                .filter(function (k) {{ return p.indexOf('/' + k) >= 0; }})).length) t = M.f[m[0]];
  else if (q.get('page') === 'article' && q.get('path[]') && M.a[q.get('path[]')]) t = M.a[q.get('path[]')];
  else if (/^\\/index\\.php/.test(p)) t = '/';
  else t = location.pathname + location.search + location.hash;   // same path on the new site
  location.replace(dest + t);
}})();
</script></body></html>
""", encoding="utf-8")
    (out / "CNAME").write_text(LEGACY_DOMAIN + "\n")
    (out / ".nojekyll").write_text("")
    (out / "robots.txt").write_text("User-agent: *\nAllow: /\n")
    (out / "README.md").write_text(
        f"# {LEGACY_DOMAIN} redirect site\n\nGenerated by `tools/build.py` of the {ABBR} site. "
        f"Every URL of {LEGACY_DOMAIN} (including the old OJS URLs) redirects to {dest('/')}.\n"
        "Do not edit by hand. Delete this repository when the domain is retired.\n", encoding="utf-8")
    return len(paths)


# --- main -------------------------------------------------------------------------
def main():
    issues = load()
    # remove previously generated files but keep PDFs (tolerate Dropbox file locks)
    for p in DOCS.iterdir() if DOCS.exists() else []:
        if p.name in ("pdf",):
            continue
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
    DOCS.mkdir(exist_ok=True)
    shutil.copytree(ASSETS, DOCS / "assets", dirs_exist_ok=True)
    if (WEB / "files").is_dir():  # downloadable files (e.g. style files)
        shutil.copytree(WEB / "files", DOCS / "files", dirs_exist_ok=True)
    if (WEB / "static").is_dir():  # files served as-is at the site root (e.g. Search Console verification)
        shutil.copytree(WEB / "static", DOCS, dirs_exist_ok=True)

    page_home(issues)
    page_archive(issues)
    for iss in issues:
        page_issue(iss, issues)
        for a in iss["articles"]:
            page_article(a)
    for name, path in CFG["pages"]:
        page_editorial() if name == "editorial-team" else page_fixed(name, path)
    page_search(issues)
    page_404()

    (DOCS / ".nojekyll").write_text("")
    (DOCS / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}{u('/sitemap.xml')}\n")
    sm = "".join(f"<url><loc>{SITE_URL}{u(p)}</loc></url>\n" for p in written if p.endswith("/"))
    (DOCS / "sitemap.xml").write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{sm}</urlset>\n',
        encoding="utf-8")
    n_art = sum(len(i["articles"]) for i in issues)
    print(f"built {len(issues)} issues, {n_art} articles -> {DOCS}  ({SITE_URL}{BASE}/)")
    n_red = build_redirect_site(issues)
    if n_red:
        print(f"built redirect site for {LEGACY_DOMAIN}: {n_red} redirects -> {REDIRECT_OUT}")


if __name__ == "__main__":
    main()
