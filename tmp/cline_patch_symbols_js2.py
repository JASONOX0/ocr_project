# Second half of the studio.js symbol patch; executed inside cline_patch_symbols_js.py (uses its rep()).
rep("async function select(id,locate=false){if(!state||writeCount||jobBusy||tool!=='select'||picking)return;",
    "async function select(id,locate=false){if(!state||writeCount||jobBusy||tool!=='select'||picking||symbolPicking)return;")
rep("$('region-fields').hidden=stage!=='regions';", "$('region-fields').hidden=stage!=='regions';$('symbol-fields').hidden=stage!=='symbols';")
rep("if(stage==='regions')regionDetails();clearTimeout(cropTimer);", "if(stage==='regions')regionDetails();if(stage==='symbols')symbolDetails();clearTimeout(cropTimer);")
rep("try{await commit(action);leaders=null;links=null;if(['leaders','regions'].includes(stage))await loadLeaders();if(stage==='regions')await loadLinks()}",
    "try{await commit(action);leaders=null;links=null;symbolsData=null;if(['leaders','regions'].includes(stage))await loadLeaders();if(stage==='regions')await loadLinks();if(stage==='symbols')await loadSymbols()}")
rep("}else{links=await post('/api/link-review',{revision:links.revision,action:'grid'",
    "}else if(stage==='symbols'){symbolsData=await post('/api/symbol-review',{revision:symbolsData.revision,action:'grid',cell_id:gridId,checked})}else{links=await post('/api/link-review',{revision:links.revision,action:'grid'")
rep("if(next==='line'&&!row()){toast('请先选择一个字符串框');return}picking=false;",
    "if(next==='line'&&!row()){toast('请先选择一个字符串框');return}picking=false;symbolPicking=false;symbolFocus=null;")
rep("const p=bounded(point(e));if(picking){const id=e.target.closest('[data-region]')",
    "const p=bounded(point(e));if(symbolPicking){const id=e.target.closest('[data-symbol]')?.dataset.symbol;if(id){symbolPicking=false;symbolFocus=null;hideTip();symbolAction('choose',{candidate_id:id})}return}if(picking){const id=e.target.closest('[data-region]')")
rep("if(picking&&!gesture&&e.pointerType!=='touch')setRegionHover(e.target.closest('[data-region]')?.dataset.region||null,e);",
    "if(picking&&!gesture&&e.pointerType!=='touch')setRegionHover(e.target.closest('[data-region]')?.dataset.region||null,e);if(symbolPicking&&!gesture&&e.pointerType!=='touch')hoverSymbolAt(e);")
rep("||picking||e.pointerType==='touch'", "||picking||symbolPicking||e.pointerType==='touch'")
rep("map.addEventListener('pointerleave',()=>setRegionHover(null));",
    "map.addEventListener('pointerleave',()=>{setRegionHover(null);if(symbolPicking&&symbolFocus){symbolFocus=null;hideTip();paint()}});")
rep("selected=null;leaders=null;links=null;leaderPromise=null;linkPromise=null;",
    "selected=null;leaders=null;links=null;leaderPromise=null;linkPromise=null;symbolsData=null;symbolPromise=null;symbolPicking=false;symbolFocus=null;")
rep("if(e.key==='Escape'){chooseTool('select');picking=false;paint()}",
    "if(e.key==='Escape'){const was=symbolPicking;chooseTool('select');picking=false;symbolPicking=false;symbolFocus=null;hideTip();paint();if(was)details()}")
rep("bind('confirm-leader',()=>lineAction('confirm'));",
    "bind('confirm-symbol',()=>symbolAction('confirm'));bind('no-symbol',()=>symbolAction('none'));bind('reset-symbol',()=>symbolAction('reset'));"
    "bind('pick-symbol',()=>{if(!row())return;symbolPicking=!symbolPicking;symbolFocus=null;hideTip();details();paint();toast(symbolPicking?'点击原图中属于当前字符串的符号；Esc 取消。':'已取消点选')});\n"
    "bind('confirm-leader',()=>lineAction('confirm'));")
