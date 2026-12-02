import fs from 'node:fs/promises';
import {PresentationFile,FileBlob} from '@oai/artifact-tool';
const root='/Users/shiqichen/Desktop/ocr_project';
const p=await PresentationFile.importPptx(await FileBlob.load(root+'/output/group_meeting_20261109/组会汇报_矢量图解析与标注核对_正式版.pptx'));
for(let i=0;i<p.slides.items.length;i++){const b=await p.export({slide:p.slides.items[i],format:'png',scale:1});await fs.writeFile(root+'/tmp/group_meeting_20261109/final-slide-'+(i+1)+'.png',new Uint8Array(await b.arrayBuffer()));}
console.log(JSON.stringify({rendered:p.slides.items.length}));
