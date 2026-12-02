"""Create detection projects for representative samples (new folders only; never touches existing projects)."""
import sys, time, secrets, json
from pathlib import Path
sys.path.insert(0, '.')
import pymupdf as fitz
from review_app.prepare import prepare
from review_app.studio import provenance
from review_app.core import read_json, atomic_json

root = Path('outputs/vector_review_projects')
for prefix in sys.argv[1:]:
    pdf = next(Path('原始矢量PDF').glob(prefix + '_*.pdf'))
    slug = 'map-' + time.strftime('%Y%m%d-%H%M%S') + '-' + secrets.token_hex(3)
    with fitz.open(pdf) as d:
        p = d[0]; p.set_rotation(0); clip = list(p.rect)
    t = time.time()
    try:
        prepare(pdf, root / slug, 1, clip, True, adaptive=True)
    except Exception as e:
        print('FAILED', pdf.name, e, flush=True); continue
    m = read_json(root / slug / 'document.json'); m['name'] = pdf.name; m['provenance'] = provenance(m['sha256'])
    atomic_json(root / slug / 'document.json', m)
    print('DONE', slug, pdf.name, round(time.time() - t, 1), 's', m['summary'], flush=True)
    time.sleep(1.1)
