import fs from 'node:fs/promises';
import {Presentation,PresentationFile} from '@oai/artifact-tool';
const dir='/Users/shiqichen/Desktop/ocr_project/tmp/group_meeting_20261109';
const proto=JSON.parse(await fs.readFile(dir+'/presentation-proto.json','utf8'));
const p=Presentation.load(proto);
const names=[['cover-map'],['split-original','split-fills','split-strokes'],['color-local','isolated-region'],['review-boxes'],['leader-method'],['S0066-before','S0066-after'],['two-leaders']];
for(let i=0;i<names.length;i++)for(let j=0;j<names[i].length;j++){const bytes=await fs.readFile(dir+'/assets/'+names[i][j]+'.png');p.slides.items[i].images.items[j].replace({blob:bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength),contentType:'image/png'});}
await(await PresentationFile.exportPptx(p)).save(dir+'/candidate-with-images.pptx');
console.log(JSON.stringify({slides:p.slides.items.length,draft:dir+'/candidate-with-images.pptx'}));
