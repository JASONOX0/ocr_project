import pymupdf as f,json,collections,math
p=f.open('1.pdf')[0]; clip=f.Rect(667.1,182,2020.4,1230.4); ds=p.get_drawings()
cs=collections.Counter();samples=[]
for i,d in enumerate(ds):
 if not clip.intersects(d['rect']):continue
 if d.get('fill') is not None and max(d['fill'])-min(d['fill'])>.03:cs['colored']+=1
 if d.get('color') is None or max(d['color'])>.35:continue
 cs['black_stroke']+=1
 if len(d['items'])<=3:
  points=[]
  for it in d['items']:
   if it[0]=='l':points += [(it[1].x,it[1].y),(it[2].x,it[2].y)]
  length=sum(math.dist(points[j],points[j+1]) for j in range(0,len(points),2))
  if 2<length<80 and points:
   samples.append((i,d['width'],d['dashes'],d['type'],length,points))
print(cs,'simple short strokes',len(samples));print('widths',collections.Counter(round(x[1],3) for x in samples).most_common(12));print('samples',samples[:12])
s=json.load(open('outputs/vector_review_projects/1/review-state.json')); print('manual',[(r['id'],r['text'],r['bbox'])for r in s['annotations'] if r['origin']=='manual'])
