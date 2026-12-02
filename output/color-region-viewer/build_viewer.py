"""Generate an offline, vector-based region inspector for 1.pdf."""
from pathlib import Path
import sys
_PROJECT=Path(__file__).resolve().parents[2]/'outputs/vector_review_projects/1'
if (_PROJECT/'associations/association-state.json').exists():
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    from review_app.color_viewer import write_color_viewer
    print(write_color_viewer(_PROJECT))
    raise SystemExit(0)

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, DecodedStreamObject
from PIL import Image
import subprocess, math
import json

ROOT=Path(__file__).resolve().parents[2]
p=PdfReader(ROOT/'1.pdf').pages[0]
res=p['/Resources']; W,H=map(float,(p.mediabox.width,p.mediabox.height))

def color(space,values):
    vals=list(map(float,values))
    if space in res.get('/ColorSpace',{}):
        spec=res['/ColorSpace'][space].get_object()
        assert spec[0]=='/Separation' and spec[2]=='/DeviceCMYK'
        fn=spec[3].get_object(); assert fn['/FunctionType']==0 and fn['/BitsPerSample']==8
        data=fn.get_data(); n=int(fn['/Size'][0]); pos=max(0,min(n-1,vals[0]*(n-1)))
        i=int(pos); j=min(i+1,n-1); t=pos-i
        vals=[((1-t)*data[4*i+k]+t*data[4*j+k])/255 for k in range(4)]
        space='/DeviceCMYK'
    if space=='/DeviceCMYK':
        c,m,y,k=vals
        rgb=[1-min(1,v+k) for v in (c,m,y)]
    elif space=='/DeviceGray': rgb=vals*3
    elif space=='/DeviceRGB': rgb=vals
    else: raise ValueError(space)
    return rgb, '#'+''.join(f'{round(max(0,min(1,v))*255):02X}' for v in rgb)

def num(v): return f'{v:.3f}'.rstrip('0').rstrip('.') or '0'
def mul(a,b):
    aa,ab,ac,ad,ae,af=a; ba,bb,bc,bd,be,bf=b
    return (aa*ba+ac*bb,ab*ba+ad*bb,aa*bc+ac*bd,ab*bc+ad*bd,aa*be+ac*bf+ae,ab*be+ad*bf+af)
ctm=(1,0,0,1,0,0); space='/DeviceGray'; vals=[0]; clips=[]; stack=[]
palette={}; path=[]; pending=None; defs=[]; shapes=[]; current=(0,0); start=(0,0)
def pt(x,y):
    a,b,c,d,e,f=ctm
    return (a*float(x)+c*float(y)+e,H-(b*float(x)+d*float(y)+f))
def coords(point): return ' '.join(map(num,point))
for args,op in p.get_contents().operations:
    if op==b'q': stack.append((ctm,space,vals[:],clips[:]))
    elif op==b'Q': ctm,space,vals,clips=stack.pop()
    elif op==b'cm': ctm=mul(ctm,tuple(map(float,args)))
    elif op==b'cs': space=str(args[0])
    elif op in (b'sc',b'scn'): vals=list(args)
    elif op in (b'k',b'rg',b'g'):
        space={b'k':'/DeviceCMYK',b'rg':'/DeviceRGB',b'g':'/DeviceGray'}[op]; vals=list(args)
    elif op==b'm':
        current=start=pt(*args); path.append('M'+coords(current))
    elif op==b'l':
        current=pt(*args); path.append('L'+coords(current))
    elif op==b'c':
        points=[pt(*args[i:i+2]) for i in (0,2,4)]; current=points[-1]
        path.append('C'+' '.join(coords(x) for x in points))
    elif op==b'v':
        points=[current,pt(*args[:2]),pt(*args[2:])]; current=points[-1]
        path.append('C'+' '.join(coords(x) for x in points))
    elif op==b'y':
        points=[pt(*args[:2]),pt(*args[2:]),pt(*args[2:])]; current=points[-1]
        path.append('C'+' '.join(coords(x) for x in points))
    elif op==b'h': path.append('Z'); current=start
    elif op==b're':
        x,y,w,h=map(float,args)
        points=[pt(x,y),pt(x+w,y),pt(x+w,y+h),pt(x,y+h)]
        path.extend([('M' if i==0 else 'L')+coords(v) for i,v in enumerate(points)])
        path.append('Z'); current=start=points[0]
    elif op in (b'W',b'W*'): pending='evenodd' if op==b'W*' else 'nonzero'
    elif op in (b'n',b'S',b's',b'f',b'F',b'f*',b'B',b'B*',b'b',b'b*'):
        if op in (b's',b'b',b'b*'): path.append('Z')
        d=' '.join(path)
        if op in (b'f',b'F',b'f*',b'B',b'B*',b'b',b'b*'):
            rgb,hexcolor=color(space,vals)
            if max(rgb)-min(rgb)>0.025:
                key=(space,tuple(map(float,vals)))
                palette.setdefault(key,len(palette)); hexcolor=f'__COLOR_{palette[key]}__'
                i=len(shapes)+1; rule='evenodd' if b'*' in op else 'nonzero'
                item=f'<path class="region" id="r{i}" data-index="{i}" data-color="{hexcolor}" data-clips="{",".join(clips)}" fill="{hexcolor}" fill-rule="{rule}" d="{d}"/>'
                shapes.append(''.join(f'<g clip-path="url(#{c})">' for c in clips)+item+'</g>'*len(clips))
        if pending:
            cid=f'clip{len(defs)}'
            defs.append(f'<clipPath id="{cid}" clipPathUnits="userSpaceOnUse"><path d="{d}" clip-rule="{pending}"/></clipPath>')
            clips=clips+[cid]; pending=None
        path=[]
assert not stack
svg=f'<svg id="map" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" role="img" aria-label="PDF 彩色填充区域，可用鼠标逐块查看"><defs>{"".join(defs)}</defs><g id="regions">{"".join(shapes)}</g><g id="highlight" pointer-events="none"></g></svg>'
# Let the same PDF renderer used for the source resolve CMYK/spot colors to sRGB.
cols=10; cell=20; rows=math.ceil(len(palette)/cols)
writer=PdfWriter(); sample=writer.add_blank_page(width=cols*cell,height=rows*cell)
sample[NameObject('/Resources')]=res.clone(writer)
commands=[]
for (sp,vs),index in palette.items():
    values=' '.join(num(v) for v in vs)
    if sp in ('/DeviceCMYK','/DeviceRGB','/DeviceGray'):
        setting=values+' '+{'/DeviceCMYK':'k','/DeviceRGB':'rg','/DeviceGray':'g'}[sp]
    else: setting=f'{sp} cs {values} scn'
    x=(index%cols)*cell; y=(rows-1-index//cols)*cell
    commands.append(f'q {setting} {x} {y} {cell} {cell} re f Q')
stream=DecodedStreamObject(); stream.set_data(('\n'.join(commands)).encode())
sample[NameObject('/Contents')]=writer._add_object(stream)
tmp=ROOT/'tmp/pdfs'; tmp.mkdir(parents=True,exist_ok=True)
with (tmp/'color-calibration.pdf').open('wb') as f: writer.write(f)
subprocess.run(['pdftoppm','-r','72','-singlefile','-png',str(tmp/'color-calibration.pdf'),str(tmp/'color-calibration')],check=True)
img=Image.open(tmp/'color-calibration.png').convert('RGB')
for index in palette.values():
    rgb=img.getpixel(((index%cols)*cell+cell//2,(index//cols)*cell+cell//2))
    svg=svg.replace(f'__COLOR_{index}__','#'+''.join(f'{v:02X}' for v in rgb))
template=(Path(__file__).parent/'viewer-template.html').read_text()
html=template.replace('<!-- VECTOR_MAP -->',svg).replace('__COUNT__',str(len(shapes))).replace('__PAGE_W__',str(W)).replace('__PAGE_H__',str(H))
out=Path(__file__).parent/'1-color-regions.html'; out.write_text(html)
print(json.dumps({'regions':len(shapes),'clip_paths':len(defs),'bytes':out.stat().st_size,'output':str(out)},ensure_ascii=False))
