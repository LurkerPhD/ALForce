#!/usr/bin/env python3
"""Render a drawio (.drawio) file to a GitHub-safe SVG, using drawio's own renderer.

Why this exists
---------------
A `.drawio` file is mxGraph XML; Markdown cannot render it.  drawio's *own*
JavaScript renderer can, but its browser viewer emits every HTML label as an
`<foreignObject>`, and GitHub strips `foreignObject` from SVG — the labels would
vanish.  So the viewer's live DOM is printed to a **vector PDF** by headless
Chromium (which understands `foreignObject` while printing) and that PDF is
converted to SVG.  Result: boxes, arrows and colors stay vector, labels survive.

No network, no drawio desktop install, no export server.

Requirements
------------
  * Chromium (found automatically under ~/.cache/puppeteer, else on PATH)
  * `js/viewer-static.min.js` from drawio (shipped with the VS Code drawio
    extension; found automatically — see `find_viewer`)
  * `pdftocairo` (poppler-utils)

Usage
-----
    python3 drawio_render.py in.drawio out.svg [--png]

`--png` also writes `out.svg.preview.png` (raster preview, for eyeballing).
"""

import glob
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile


def _glob_first(patterns):
    """First hit across `patterns`, newest-looking first (paths may be globs)."""
    for pat in patterns:
        hits = sorted(glob.glob(os.path.expanduser(pat)), reverse=True)
        if hits:
            return hits[0]
    return None


def find_chrome():
    return _glob_first(["~/.cache/puppeteer/chrome/*/chrome-linux64/chrome"]) \
        or shutil.which("chromium") or shutil.which("chromium-browser") \
        or shutil.which("google-chrome") or shutil.which("google-chrome-stable")


def find_viewer():
    """Locate drawio's bundled static viewer (`viewer-static.min.js`)."""
    return _glob_first([
        # VS Code drawio extension (hediet.vscode-drawio) ships the webapp
        "~/.vscode/extensions/hediet.vscode-drawio-*/drawio/src/main/webapp/js/viewer-static.min.js",
        "~/.vscode/extensions/*drawio*/**/js/viewer-static.min.js",
        # a drawio desktop install / extraction
        "/opt/drawio/js/viewer-static.min.js",
        "/usr/share/drawio/js/viewer-static.min.js",
        "**/drawio/src/main/webapp/js/viewer-static.min.js",
    ])


# The host box must be big enough that the viewer renders at 1:1 — it never
# scales *up* past 1, but it does shrink to fit a small container, which would
# both blur the output and clip the diagram.  After GraphViewer.processElements()
# the <svg>'s own box is the diagram's true extent; the printed page is sized to
# exactly that, so the PDF (and the SVG) carry the diagram and nothing else.
PAGE = r"""<!doctype html><html><head><meta charset='utf-8'>
<style>html,body{margin:0;padding:0;overflow:hidden}.mxgraph{width:4000px;height:4000px}</style>
</head><body>
<div class='mxgraph' data-mxgraph='__CFG__'></div>
<script src='viewer-static.min.js' onload="try{
  GraphViewer.processElements();
  var svg=document.querySelector('.mxgraph').getElementsByTagName('svg')[0];
  if(!svg){document.title='NOSVG';}else{
    var r=svg.getBoundingClientRect();
    var W=Math.ceil(r.width),H=Math.ceil(r.height);
    var st=document.createElement('style');
    st.textContent='@page{size:'+W+'px '+H+'px;margin:0}html,body{width:'+W+'px;height:'+H+'px;overflow:hidden}';
    document.head.appendChild(st);
    document.title='DONE '+W+'x'+H+' fobj='+svg.getElementsByTagName('foreignObject').length;
  }
}catch(e){document.title='ERR:'+e.message}"></script>
</body></html>
"""


def render_page(drawio_path, workdir):
    """Write the host page (viewer + inlined mxGraphModel) into `workdir`."""
    raw = open(drawio_path, encoding="utf-8").read()
    m = re.search(r"<mxGraphModel\b.*?</mxGraphModel>", raw, re.S)
    if not m:
        sys.exit("no <mxGraphModel> in " + drawio_path)
    # The config must be a *parse-time* inline attribute: GraphViewer scans for
    # `data-mxgraph` when the script loads, so it cannot be attached later.
    cfg = {"nav": False, "toolbar": None, "resize": True, "lightbox": False,
           "xml": m.group(0)}
    page = PAGE.replace("__CFG__", html.escape(json.dumps(cfg), quote=True))
    shutil.copyfile(find_viewer(), os.path.join(workdir, "viewer-static.min.js"))
    open(os.path.join(workdir, "page.html"), "w", encoding="utf-8").write(page)


CHROME_FLAGS = ["--headless=new", "--no-sandbox", "--disable-gpu",
                "--disable-dev-shm-usage", "--allow-file-access-from-files",
                "--run-all-compositor-stages-before-draw"]


def export(drawio_path, out_svg, keep_png=False):
    chrome, viewer, cairo = find_chrome(), find_viewer(), shutil.which("pdftocairo")
    for what, path in (("chromium", chrome), ("viewer-static.min.js", viewer),
                       ("pdftocairo", cairo)):
        if not path:
            sys.exit("missing %s (see the docstring for where each is looked for)" % what)

    with tempfile.TemporaryDirectory() as d:
        render_page(drawio_path, d)
        url = "file://" + os.path.join(d, "page.html")

        # Sanity-check the render *before* printing: GraphViewer.processElements()
        # is asynchronous, so a broken page would silently produce a blank PDF.
        dom = subprocess.run([chrome] + CHROME_FLAGS + ["--virtual-time-budget=12000",
                             "--dump-dom", url], capture_output=True, text=True,
                             timeout=180).stdout
        title = re.findall(r"<title>([^<]*)</title>", dom)
        if not title or not title[0].startswith("DONE"):
            sys.exit("page did not render: %s" % (title or "no title"))

        pdf = os.path.join(d, "out.pdf")
        subprocess.run([chrome] + CHROME_FLAGS + ["--virtual-time-budget=12000",
                        "--no-pdf-header-footer", "--print-to-pdf=" + pdf, url],
                       capture_output=True, text=True, timeout=180)
        if not os.path.exists(pdf) or os.path.getsize(pdf) < 1000:
            sys.exit("print-to-pdf produced nothing")

        conv = os.path.join(d, "conv.svg")
        subprocess.run([cairo, "-svg", pdf, conv], check=True, timeout=120)
        svg = open(conv, encoding="utf-8").read()

        if keep_png:
            subprocess.run([cairo, "-png", "-r", "110", "-singlefile", pdf,
                            os.path.join(d, "preview")], check=True, timeout=120)
            shutil.copyfile(os.path.join(d, "preview.png"), out_svg + ".preview.png")

    # Drop the fixed pt box so the SVG scales to its container (GitHub, a
    # Markdown renderer, a browser zoom) instead of being pinned to print size.
    svg = re.sub(r'(<svg\b[^>]*?)\s+width="[^"]*"', r"\1", svg, count=1)
    svg = re.sub(r'(<svg\b[^>]*?)\s+height="[^"]*"', r"\1", svg, count=1)
    open(out_svg, "w", encoding="utf-8").write(svg)
    print("%s: %d bytes  rendered=%s  foreignObject=%d  <text>=%d  <image>=%d" % (
        out_svg, len(svg), title[0], svg.count("foreignObject"), svg.count("<text"),
        svg.count("<image")))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        sys.exit(__doc__.strip().split("Usage")[-1].strip())
    export(args[0], args[1], keep_png=("--png" in sys.argv))
