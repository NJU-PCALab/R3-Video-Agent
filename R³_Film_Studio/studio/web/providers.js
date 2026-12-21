export function settings({api,esc:e,toast},modal,options,hw,target){
 const box=document.querySelector('#modalBody');
 let vendors=options.providers||[];
 if(!vendors.length){toast("请刷新工作台，加载模型设置");return}
 function select(id){
 const v=vendors.find(x=>x.id===id)||vendors[0];
 modal("设置 API Key",`<div class="keys"><nav aria-label="API 服务商">${vendors.map(x=>`<button type="button" data-k="${e(x.id)}" aria-pressed="${v===x}"><span>${e(x.label.split(' ·')[0])}</span>${x.configured?'<i title="已保存"></i>':''}</button>`).join('')}</nav>
 <form autocomplete="off"><div class="micro">CLOUD  /  ${e(v.host)}</div><h3>${e(v.label)}</h3>
 <p class="minor">${v.id==='gemini'?'支持编剧、选角、视觉和音视频评审。完整制片需要 Gemini 音视频评审。':v.id==='doubao'?'用于编剧、选角和视觉评审。可填模型 ID 或接入点 ID。':'用于剧本、角色和分镜。视觉与音视频评审请另选多模态模型。'}</p>
 <label class="field">模型 ID<input name="model" required spellcheck="false" maxlength="110" value="${e(v.model)}"></label>
 <label class="field">API Key<input type="password" name="secret" maxlength="512" autocomplete="new-password" placeholder="${v.configured?'已保存 · 留空保留原密钥':'粘贴服务商提供的 API Key'}"></label>
 <p class="minor">仅在自己的本机工作台填写。密钥保存在该部署的私有目录，同一部署共用。保存不会发起付费请求。</p>
 <div class="actions"><button class="primary">保存 API Key</button>${v.configured?'<button type="button" class="secondary" data-clear>移除密钥</button>':''}</div><div role="status"></div></form></div>
 <section class="local-models"><div class="micro">LOCAL  /  本地生成</div><p>Qwen Image · 图像　 H3 Pika 6 · 视频与参考音色</p><span class="minor">${(hw.devices||[]).map(d=>e('GPU '+d.index+' · '+d.name+'  '+(d.load??'—')+'%')).join('　')||'暂未读取到设备状态'}</span></section>`);
 box.querySelectorAll('[data-k]').forEach(b=>b.onclick=()=>select(b.dataset.k));
 const f=box.querySelector('form'),del=f.querySelector('[data-clear]');
 const secret=f.elements.secret, status=f.querySelector('[role=status]');
 if(!['localhost','127.0.0.1','[::1]'].includes(location.hostname)){
   secret.disabled=true;f.querySelectorAll('button,input').forEach(x=>x.disabled=true);
   status.textContent='当前是共享预览。请在自己安装的本机工作台配置 Key。';
   f.onsubmit=event=>event.preventDefault();
   return;
 }
 async function save(remove){
 if(!remove&&!v.configured&&!secret.value.trim()){status.textContent='请填写 API Key';return}
 const body={provider:v.id,model:f.elements.model.value.trim(),key:remove?'':secret.value.trim(),remove};
 secret.value='';box.querySelectorAll('button').forEach(b=>b.disabled=true);
 try{const res=await api('providers',body);vendors=res.providers;
 const bound=form?.elements.namedItem(role);
 if(!remove && bound?.tagName==='SELECT' && Array.from(bound.options).some(o=>o.value===v.id)){
   bound.value=v.id;
   bound.dispatchEvent(new Event('input',{bubbles:true}));
   bound.dispatchEvent(new Event('change',{bubbles:true}));
 }
 document.querySelectorAll("form[data-role-keys]").forEach(el=>el.refreshKeys?.(vendors));
 if(f.isConnected){select(v.id);box.querySelector('[role=status]').textContent=remove?'已移除':'已保存 · 尚未验证服务商额度';}
 toast(remove?'已移除 API Key':'已保存，关闭窗口后可继续制作');
 }catch(err){status.textContent=err.message;box.querySelectorAll('button').forEach(b=>b.disabled=false)}
 }
 f.onsubmit=event=>{event.preventDefault();save(false)};
 if(del)del.onclick=()=>{if(del.dataset.armed)save(true);else{del.dataset.armed='1';del.textContent='确认移除？'}};
 }
 const role=target?.dataset.keys;
 const form=target?.closest("form");
 select(role==="audio"?"gemini":form?.elements.namedItem(role||"writer_api")?.value||vendors[0].id);
}

export function roleKeys(form,opts){
 if(!opts.providers?.length)return;
 form.dataset.roleKeys="1";
 let providers=opts.providers;
 const buttons=[];
 for(const name of ['writer_api','cast_api','visual_api','audio']){
   const select=form.elements.namedItem(name);
   const fixed=form.querySelector('[data-audio-key]');
   if(!select && !fixed) continue;
   const field=select?.closest("label")||fixed;
   const wrap=document.createElement("div");wrap.className="provider-field";
   field.before(wrap);wrap.append(field);
   const b=document.createElement("button");
   b.type="button";b.className="role-key";b.dataset.keys=name;
   wrap.append(b);
   buttons.push([select,b]);
 }
 function redraw(next){
   if(Array.isArray(next))providers=next;
   for(const [select,b] of buttons){
     const vendor=providers.find(x=>x.id===(select?.value||'gemini'));
     b.textContent=select?.disabled?'已手动指定角色':vendor?.configured?'✓ 已配置 · 修改 Key':'＋ 设置 API Key';
     b.disabled=!!select?.disabled;
     b.dataset.ready=String(!!vendor?.configured);
     b.title=(vendor?.label||'')+' · '+(vendor?.model||'');
   }
 }
 form.refreshKeys=redraw;
 form.addEventListener('change',()=>redraw());
 form.addEventListener('input',()=>queueMicrotask(()=>redraw()));
 redraw();
}
