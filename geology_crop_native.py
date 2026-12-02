"""Crop a large geological map without changing its pixel scale.

Native overlapping tiles keep source coordinates. Only the optional HTML
navigation thumbnails are resized; all actual PNG crops are lossless 1:1 pixels.
"""
from pathlib import Path
import argparse
import html
import json
import math
from PIL import Image


def axis_starts(start,end,tile_size,overlap):
    if tile_size<=0 or not 0<=overlap<tile_size:
        raise ValueError('Require tile_size > 0 and 0 <= overlap < tile_size')
    length=end-start
    if length<=0:raise ValueError('Empty region')
    if length<=tile_size:return [start]
    count=math.ceil((length-tile_size)/(tile_size-overlap))+1
    return [round(start+i*(length-tile_size)/(count-1)) for i in range(count)]


def tile_boxes(region,tile_size=2048,overlap=512):
    x,y,xx,yy=region
    return [[a,b,min(xx,a+tile_size),min(yy,b+tile_size)]
            for b in axis_starts(y,yy,tile_size,overlap)
            for a in axis_starts(x,xx,tile_size,overlap)]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image');p.add_argument('--out-dir',required=True)
    p.add_argument('--region',type=int,nargs=4,metavar=('X0','Y0','X1','Y1'))
    p.add_argument('--tile-size',type=int,default=2048)
    p.add_argument('--overlap',type=int,default=512)
    args=p.parse_args();Image.MAX_IMAGE_PIXELS=600_000_000
    source=Image.open(args.image)
    if source.width*source.height>600_000_000:p.error('Source exceeds explicit 600 MP safety limit')
    region=args.region or [0,0,*source.size]
    x,y,xx,yy=region
    if not (0<=x<xx<=source.width and 0<=y<yy<=source.height):p.error('Region outside source image')
    try:boxes=tile_boxes(region,args.tile_size,args.overlap)
    except ValueError as e:p.error(str(e))
    out=Path(args.out_dir)
    if out.exists() and any(out.iterdir()):p.error('Choose a new, empty output directory')
    out.mkdir(parents=True,exist_ok=True);(out/'thumbs').mkdir()
    records=[];cards=[]
    for i,box in enumerate(boxes,1):
        name=f'tile_{i:03d}';crop=source.crop(box);crop.save(out/(name+'.png'))
        records.append({'id':name,'bbox':box,'coordinate_origin':box[:2],
                        'file':name+'.png','size':list(crop.size)})
        crop.thumbnail((320,260));crop.save(out/'thumbs'/(name+'.jpg'),quality=88)
        cards.append(f'<article><a href="{name}.png"><img src="thumbs/{name}.jpg"><br>{name}</a><p>{box}</p></article>')
    result={'source':str(Path(args.image).resolve()),'source_size':list(source.size),
            'source_region':region,'tile_size':args.tile_size,'overlap':args.overlap,
            'native_pixel_crops':True,'resampling':'none for PNG crops; thumbnails only are resized',
            'coordinate_system':'half-open xyxy in original source pixels',
            'note':'Tiles intentionally overlap. A label crossing a boundary must be deduplicated if raster detection is run per tile. PDF-outline detection in this project groups the full map before cropping, so it does not break labels at tile boundaries.',
            'samples':records}
    (out/'manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    (out/'index.html').write_text('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>27 原始像素小图</title><style>body{font:17px system-ui;margin:30px}main{display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:18px}article{border:1px solid #ccc;padding:12px}img{max-width:100%;height:260px;object-fit:contain}p{font-size:13px}a{color:#115ac0}</style><h1>27.png：原始像素重叠裁图</h1><p>这里只是裁剪，不是缩小。点击缩略图打开 1:1 PNG；各块有重叠，避免边界切断字符串。坐标见 manifest.json。</p><main>'+''.join(cards)+'</main></html>',encoding='utf-8')
    print(json.dumps({'tiles':len(records),'source_size':list(source.size),'region':region,'native_pixel_crops':True,'out_dir':str(out.resolve())},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
