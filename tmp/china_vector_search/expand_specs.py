from pathlib import Path
import json
b=Path('tmp/china_vector_search');old=Path('output/china_vector_samples_20261122');specs=[]
for v in json.loads((old/'manifest.json').read_text())[:13]:specs.append({'name':v['name'][3:],'source':v['source'].split('/')[-1][:-4],'page':v['source_pdf_page'],'clip':v['clip_pdf_points'],'figure':v['figure'],'source_url':v['source_url']})
new=[
('秦岭中部_区域地质图','nju_9987',3,[.20,.12,.79,.305],'图1a'),
('秦岭两河口_岩体地质图','nju_9987',3,[.20,.30,.79,.505],'图1b'),
('内蒙古阿鲁科尔沁旗_林西组地质图','nju_9988',3,[.18,.12,.80,.395],'图1'),
('河北窟窿山_复式岩体地质图','nju_9990',3,[.20,.42,.80,.845],'图1'),
('四川甲基卡_稀有金属矿区地质图','nju_9991',3,[.235,.12,.77,.55],'图1'),
('华南陡山沱期_古地理分布图','nju_9993',3,[.19,.12,.81,.42],'图1'),
('云南宾川_峨眉山火山岩地质图','nju_9989',3,[.10,.12,.52,.465],'图1'),
('塔里木及敦煌地区_地质简图','nju_10001',2,[.15,.58,.85,.855],'图1'),
('甘肃敦煌_东巴兔山地质图','nju_10001',3,[.25,.55,.74,.85],'图2'),
('大别山_地质简图','nju_10003',3,[.23,.14,.78,.477],'图1a'),
('内蒙古白乃庙_研究区地质图','nju_10005',3,[.165,.13,.84,.492],'图1b及位置小图'),
('甘肃邓家沟_石英岩矿区地质图','sc_88B703283E66431CB42221FEA0971666',2,[.095,.12,.91,.59],'图1'),
('陕西南部_大地构造分区图','sc_1459CB07145F47FA86A237E71E20BE69',3,[.09,.05,.92,.415],'图1'),
('陕西略阳_煎茶岭矿区地质图','sc_1459CB07145F47FA86A237E71E20BE69',4,[.05,.055,.90,.43],'图2'),
('新疆阿拉尔_地质简图','sc_C9D6D0E07E134D9A95A12FFBA3B927DE',4,[.17,.115,.84,.59],'图2'),
('内蒙古乌拉山_区域地质图','xbdz',3,[.025,.065,.98,.49],'图1'),
('内蒙古乌拉山_矿区局部地质图','xbdz',4,[.135,.08,.88,.535],'图2'),
('河南熊耳山_矿集区地质图','xiongershan',4,[.255,.145,.83,.46],'图1'),
('河南菁坪沟_金银矿床地质图','xiongershan',5,[.17,.115,.84,.535],'图2'),
('青海东昆仑_洪水河区域构造图','xbdz_2026071',3,[.095,.455,.925,.69],'图1a'),
('青海洪水河_矿区地质图','xbdz_2026071',3,[.095,.69,.925,.85],'图1b'),
('青海洪水河_矿点地质图','xbdz_2026071',4,[.165,.50,.865,.895],'图2'),
('青海沟里_区域地质图','xbdz_2025085',3,[.10,.145,.52,.405],'图1a'),
('青海沟里_采样区地质图','xbdz_2025085',3,[.10,.405,.52,.60],'图1b'),
('北秦岭_构造地质图','xbdz_2025087',3,[.19,.12,.89,.345],'图1a'),
('河南寨根_峡河岩群地质图','xbdz_2025087',3,[.19,.345,.89,.66],'图1b'),
('江南造山带_岩浆岩地质分布图','geomech_2026103',4,[.20,.12,.89,.535],'图1'),
('南岭_区域构造及矿产地质图','geomech_2026126',3,[.135,.57,.98,.88],'图1'),
('湖南老鸦巢_矿田地质图','geomech_2026126',5,[.125,.12,.445,.55],'图2a'),
('广西下雷龙邦_研究区地质图','geomech_2026087',4,[.145,.12,.95,.505],'图1'),
('广西下雷龙邦_含锰岩系地质图','geomech_2026087',5,[.18,.12,.98,.44],'图2'),
('广西下雷_锰矿区地质图','geomech_2026087',6,[.15,.12,.95,.46],'图3a'),
('山东胶东半岛_地质矿产图','geomech_2026094',4,[.155,.445,.98,.69],'图1b'),
('黑龙江杂岩带_区域地质图','geomech_2026050',5,[.22,.12,.81,.60],'图1，含邻区构造背景'),
('黑龙江依兰_地区地质图','geomech_2026050',6,[.25,.23,.71,.535],'图2'),
('南岭中段_构造地质格架图','geomech_2026126',11,[.125,.11,.505,.495],'图8a'),
]
lookup={x['id']:x for fn in ['harvest.json','science_harvest.json','xml_harvest.json'] for x in json.loads((b/fn).read_text())}
lookup.update({'nju_'+x['id']:x for x in json.loads((b/'harvest.json').read_text())});lookup.update({'xbdz':{'source_url':'https://xbdz.net.cn/cn/article/pdf/preview/10.19751/j.cnki.61-1149/p.2021.02.020.pdf'},'xiongershan':{'source_url':'https://pubs.cstam.org.cn/data/article/dzlxxb/preview/pdf/2023121.pdf'}})
import pymupdf as f,shutil
for name,id,page,rel,fig in new:
 p=old/'sources'/(id+'.pdf')
 if not p.exists():shutil.copyfile(b/(id+'.pdf'),p)
 with f.open(p) as d:r=d[page-1].rect;clip=[rel[0]*r.width,rel[1]*r.height,rel[2]*r.width,rel[3]*r.height]
 specs.append({'name':name,'source':id,'page':page,'clip':clip,'figure':fig,'source_url':lookup[id]['source_url'],'article_title':lookup[id].get('title','')})
(b/'selected_specs.json').write_text(json.dumps(specs,ensure_ascii=False,indent=2));print('selected',len(specs))
