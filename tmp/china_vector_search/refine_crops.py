import json
from pathlib import Path
b=Path('tmp/china_vector_search');a=json.loads((b/'selected_specs.json').read_text())
px={14:[120,90,431,246],15:[120,245,431,379],25:[56,73,495,438],26:[51,46,401,311],27:[30,46,421,300],28:[92,96,444,478],29:[13,37,438,314],30:[70,52,381,400],33:[51,334,485,516],34:[51,518,485,641],36:[52,98,258,280],37:[52,280,258,430],38:[91,97,444,269],39:[92,271,444,512],40:[95,87,457,400],41:[73,411,480,632],42:[70,84,252,400],43:[73,84,474,382],44:[82,84,469,316],45:[73,84,474,326],46:[74,327,476,502],48:[146,165,404,394],49:[70,84,278,366],50:[58,84,297,309],51:[90,88,462,408]}
for i,box in px.items():a[i-1]['clip']=[v/.9 for v in box]
a[16]['clip']=[125,345,490,735]
a[41]['name']='湖南水口山_矿田地质图';a[41]['figure']='图2a，图例共用原图右侧图例，见来源论文'
# The paleogeographic figure uses raster-painted color bands; omit it from the strict vector testing set.
# The extra Tarim panel includes adjacent non-Chinese cratons; retain the 50 China-focused samples instead.
a=[s for i,s in enumerate(a,1) if i not in [19,52]]
(b/'selected_specs.json').write_text(json.dumps(a,ensure_ascii=False,indent=2));print(len(a))
