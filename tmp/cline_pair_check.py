import json, pymupdf as fitz
m = json.load(open('output/china_vector_50_20261122/manifest.json'))
base = 'output/china_vector_50_20261122/'
for r in m:
    a = fitz.open(base + r['original_pdf']); b = fitz.open(base + r['outlined_pdf'])
    pa, pb = a[0], b[0]
    words = pa.get_text('words')
    print(r['id'], len(a), len(b), tuple(round(v, 2) for v in pa.rect), tuple(round(v, 2) for v in pb.rect), pa.rotation, pb.rotation, 'words', len(words), 'outl_draw', len(pb.get_drawings()), 'orig_draw', len(pa.get_drawings()))
for f in ['outputs/vector_review_projects/map-20261122-154622-a2ca2c', 'outputs/vector_review_projects/map-20261122-165744-9e9ba8', 'outputs/vector_review_projects/map-20261122-171318-7b5626']:
    d = json.load(open(f + '/document.json')); print(f, d['summary'], d['clip_method'])
