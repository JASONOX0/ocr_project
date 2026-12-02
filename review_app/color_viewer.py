"""Self-contained color-first viewer generated from canonical association geometry."""
from pathlib import Path
import json
import os
import shutil


def render_color_viewer(payload):
    assets=Path(__file__).resolve().parent
    data={**payload,'online_url':payload.get('online_url','http://127.0.0.1:8766/regions.html?project=1')}
    encoded=json.dumps(data,ensure_ascii=False,separators=(',',':'),allow_nan=False).replace('<','\\u003c')
    template=(assets/'regions.html').read_text(encoding='utf-8')
    css=(assets/'regions.css').read_text(encoding='utf-8')
    js=(assets/'regions.js').read_text(encoding='utf-8').replace('</script','<\\/script')
    return template.replace('<link rel="stylesheet" href="/regions.css">','<style>'+css+'</style>').replace(
        '<script id="embedded-color-data" type="application/json">null</script>',
        '<script id="embedded-color-data" type="application/json">'+encoded+'</script>').replace(
        '<script src="/regions.js"></script>','<script>'+js+'</script>')


def write_color_viewer(folder,target=None,update_original=True):
    from .association import association_payload
    folder=Path(folder).resolve();payload=association_payload(folder)
    if 'page_size' not in payload['document']:return None
    output=Path(target) if target else folder/'associations/color-regions-with-labels.html'
    html=render_color_viewer(payload)
    def write(path):
        path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_name(path.name+'.tmp')
        temp.write_text(html,encoding='utf-8');os.replace(temp,path)
    write(output)
    root=Path(__file__).resolve().parents[1]
    if update_original and folder==root/'outputs/vector_review_projects/1':
        original=root/'output/color-region-viewer/1-color-regions.html'
        backup=original.with_name('1-color-regions-before-label-links.html')
        if original.exists() and not backup.exists():shutil.copyfile(original,backup)
        write(original)
    return output
