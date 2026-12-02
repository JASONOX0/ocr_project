from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, NameObject
from collections import Counter
from pathlib import Path

src=PdfReader('1.pdf')
page=src.pages[0]
ops=page.get_contents().operations
resources=page['/Resources']
# The source has two spot color spaces with one-dimensional sampled CMYK functions.
def rgb(space,values):
    vals=[float(v) for v in values]
    if space in resources.get('/ColorSpace',{}):
        spec=resources['/ColorSpace'][space].get_object()
        assert spec[0]=='/Separation' and spec[2]=='/DeviceCMYK'
        fn=spec[3].get_object()
        assert fn['/FunctionType']==0 and fn['/BitsPerSample']==8
        data=fn.get_data(); count=int(fn['/Size'][0]); pos=max(0,min(count-1,vals[0]*(count-1)))
        i=int(pos); j=min(i+1,count-1); a=pos-i
        vals=[((1-a)*data[i*4+k]+a*data[j*4+k])/255 for k in range(4)]
        space='/DeviceCMYK'
    if space=='/DeviceCMYK':
        c,m,y,k=vals
        return [1-min(1,t+k) for t in (c,m,y)]
    if space=='/DeviceGray': return vals*3
    if space=='/DeviceRGB': return vals
    raise ValueError(space)

paints={b'S',b's',b'f',b'F',b'f*',b'B',b'B*',b'b',b'b*'}
outputs={kind:[] for kind in ['color_regions','strokes','images']}
counts=Counter()
space='/DeviceGray'; values=[0]; stack=[]
for args,op in ops:
    if op==b'q': stack.append((space,values[:]))
    elif op==b'Q': space,values=stack.pop()
    elif op==b'cs': space=str(args[0])
    elif op in (b'sc',b'scn'): values=list(args)
    elif op==b'k': space='/DeviceCMYK'; values=list(args)
    elif op==b'rg': space='/DeviceRGB'; values=list(args)
    elif op==b'g': space='/DeviceGray'; values=list(args)
    if op in paints:
        fills=op in {b'f',b'F',b'f*',b'B',b'B*',b'b',b'b*'}
        strokes=op in {b'S',b's',b'B',b'B*',b'b',b'b*'}
        col=rgb(space,values)
        chromatic=max(col)-min(col)>0.025
        for kind in outputs:
            newop=b'n'
            if kind=='color_regions' and fills and chromatic:
                newop=b'f*' if b'*' in op else b'f'
            elif kind=='strokes' and strokes:
                newop=b's' if op in {b's',b'b',b'b*'} else b'S'
            outputs[kind].append((args,newop))
            if newop!=b'n': counts[kind]+=1
    elif op==b'Do':
        obj=resources['/XObject'][args[0]].get_object()
        assert obj['/Subtype']=='/Image', 'Source contains a Form requiring recursive filtering'
        outputs['images'].append((args,op)); counts['images']+=1
    else:
        for out in outputs.values(): out.append((args,op))

for kind,filtered in outputs.items():
    writer=PdfWriter(); p=writer.add_page(page)
    content=ContentStream(None,writer); content.operations=filtered
    p[NameObject('/Contents')]=writer._add_object(content)
    # Drop unused raster resources so vector-only files contain no image objects.
    if kind!='images': p['/Resources'].pop(NameObject('/XObject'),None)
    p.compress_content_streams()
    dest=Path('output/pdf')/f'1_{kind}.pdf'
    with dest.open('wb') as out: writer.write(out)
    check=PdfReader(dest)
    print(dest, 'retained painting operations:',counts[kind], 'bytes:',dest.stat().st_size,flush=True)
