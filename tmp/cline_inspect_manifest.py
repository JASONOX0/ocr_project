import json
m = json.load(open('output/china_vector_50_20261122/manifest.json'))
for r in m:
    print(r['id'] if 'id' in r else '', r['name'][:26], r['source'][:22], 'fig', r['figure'], 'paths', r['vector_paths_visible'], 'fill', r['filled_paths_visible'],
          'col', r['colored_filled_paths_visible'], 'img', r['image_operations_visible'], round(r['largest_image_bbox_fraction'] or 0, 2),
          'font', r['original_font_resources'], 'txt', r['original_extractable_text_chars'], '|', (r.get('raster_note') or '')[:40])
