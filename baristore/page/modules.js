"use strict";
// Only host components render module data. No module supplies markup or event handlers.
let mods = { enabled: false, items: [], repos: [], updates: {} };
const moduleById = id => mods.items.find(r => r.manifest.id === id);
const hasFeature = (r,k) => r && r.enabled && mods.enabled && r.manifest[k] && r.settings[k] !== false;
const activeModules = k => mods.enabled ? mods.items.filter(r => r.enabled && (!k || hasFeature(r,k))) : [];
const moduleIcon = m => m.icon ? `<img class="micon" alt="" src="data:image/png;base64,${m.icon}">` : sq("puzzle", COLOURS.indigo);
const modTitle = r => `<bdi>${esc(r.manifest.name)}</bdi>${r.key ? "" : ` <small class="mwarn">${t("Unsigned")}</small>`}`;
const moduleLabels = () => ({processor:t("IPA processing"), sources:t("Sources"), featured:t("Featured"), news:t("News"),
  destination:t("Other Installs"), commands:t("Shortcuts"), folder:t("My Apps"), language:t("Language"),
  build:"IPA",info:"Info.plist",resources:t("App resources"),entitlements:"Entitlements",
  rename:t("Rename App"), icon:t("App icon"), increased_memory:t("Increased Memory Limit"), remove_extensions:t("Remove extensions"),
  requests:t("App access"), apps:t("My Apps"), pairing:t("Pairing"), certificate:t("Certificates")});
async function moduleCall(op, args={}, redraw=true) {
  const r = await act("modules", {op,...args}, false);
  if (!r.ok) { toast(r.message, true); if(redraw) render(); return null; }
  if (r.model) {
    mods = {...r.model, updates:r.updates, rev:r.rev};
    chromeMade = false;
    if(redraw) render();
  }
  return r;
}
function moduleToggle([_,key,id,field], value) {
  if(key==="install")return chooseModuleValue(id,field,Number(value));
  if(key==="access")return moduleCall("revoke",{id,value:!value});
  moduleCall(key,{id,key:field,value});
}
const moduleSections = r => Object.keys(moduleLabels()).filter(k => hasFeature(r,k) && ["sources","news","featured","folder","requests"].includes(k) && !(k==="requests"&&r.revoked));
VIEWS.modules = () => pageHtml(t("Modules"), `<div class="card ics">
  ${toggleRow("mod:master", t("Enable modules"), mods.safe ? t("Safe Mode") : "", mods.enabled,false,sq("puzzle",COLOURS.indigo))}
  ${navRow("addModule()",sq("plus",COLOURS.blue),t("Add module"))}
  ${navRow("push({kind:'repositories'})",sq("layers",COLOURS.orange),t("Module repositories"))}</div>
  ${mods.items.length ? lab(t("Installed")) + `<div class="card ics">${mods.items.map(r=>navRow(`push({kind:'module',id:'${r.manifest.id}'})`,moduleIcon(r.manifest),modTitle(r),r.enabled && mods.enabled ? ver(r.manifest.version) : t("Off"))).join("")}</div>` : ""}
  ${foot(t("Turning modules off keeps your individual settings."))}`);
VIEWS.module = p => {
  const r = moduleById(p.id);
  if (!r) return pageHtml(t("Modules"),"");
  const m = r.manifest, settings = Object.entries(r.settings), features = moduleSections(r);
  return pageHtml(t("Module settings"), `<div class="card ics">
    ${toggleRow("mod:toggle:"+m.id,modTitle(r),esc(m.author)+" · "+ver(m.version),r.enabled,false,moduleIcon(m))}
    ${navRow(`moduleDetails('${m.id}')`,sq("shield",COLOURS.green),t("Permissions"))}
    ${m.requests?.length&&r.revoked?toggleRow("mod:access:"+m.id,t("App access"),"",false,false,sq("shield",COLOURS.blue)):""}</div>
    ${m.featured?.some(x=>x.account)?`<div class="card">${navRow(`moduleCall('disconnect',{id:'${m.id}'})`,"",t("Disconnect provider"))}</div>`:""}
    ${settings.length ? lab(t("Settings"))+`<div class="card">${settings.map(([k,v])=>toggleRow("mod:setting:"+m.id+":"+k,moduleLabels()[k],"",v,false)).join("")}</div>`:""}
    ${m.preferences ? `<div class="card">${Object.entries(m.preferences).map(([k,v])=>toggleRow("mod:preference:"+m.id+":"+k,esc(v.title),"",r.preferences[k],false)).join("")}</div>`:""}
    ${hasFeature(r,"commands") ? `<div class="card">${Object.keys(m.commands).filter(k=>m.commands[k]==="run").map(k=>navRow(`runModuleCommand('${m.id}','${k}')`,"",esc(k))).join("")}</div>`:""}
    ${features.length ? lab(t("Actions"))+`<div class="card">${features.map(k=>navRow(`moduleFeature('${m.id}','${k}')`,"",moduleLabels()[k])).join("")}</div>`:""}
    <div class="card ics mgroup">${m.updateURL ? navRow(`reviewModule({id:'${m.id}',url:moduleById('${m.id}').manifest.updateURL})`,sq("update",COLOURS.blue),t("Update")):""}
    ${navRow(`removeModule('${m.id}')`,sq("trash",COLOURS.red),t("Remove module"))}</div>`);
};
function removeModule(id) {
  ask({title:t("Remove module"),message:t("Remove its files and permissions? Installed apps stay on the device."),ok:t("Remove"),danger:true,
    run:async()=>{if(await moduleCall("remove",{id},false))goBack();}});
}
function modulePick(title, rows) {
  if(!rows.length) return inform({title,message:t("No apps.")});
  ask({title,picks:rows.map(x=>x.run),html:`<div class="signers mbox">${rows.map((x,i)=>`<button class="signer" onclick="picked(${i})">${x.icon||""}
    <div class="grow"><div class="b" dir="auto">${esc(x.name)}</div>${x.note?`<div class="small muted">${esc(x.note)}</div>`:""}</div>${chev()}</button>`).join("")}</div>`});
}
function addModule() {
  modulePick(t("Add module"),[
    {name:t("From URL"),icon:sq("link",COLOURS.blue),run:()=>moduleAddress(false)},
    {name:t("From Files"),note:".bsm",icon:sq("folder",COLOURS.indigo),run:()=>pickFile(".bsm,application/zip,application/octet-stream",async file=>{
      if(file.size>524288)return toast(t("Invalid module."),true);
      const reader=new FileReader();
      reader.onload=()=>reviewModule({data:String(reader.result).split(",")[1]});
      reader.readAsDataURL(file);
    },"file")}]);
}
function moduleAddress(repo) {
  let value;
  ask({title:repo?t("Add repository"):t("Add module"),ok:t("Continue"),
    html:`<input id="modurl" class="field" type="url" autocapitalize="none" placeholder="https://example.org/${repo?"catalog.json":"module.bsm"}">`,
    check:()=>{value=document.getElementById("modurl").value.trim();return value.startsWith("https://");},
    run:()=>repo?moduleCall("repo",{value}):reviewModule({url:value})});
}
VIEWS.repositories=()=>pageHtml(t("Module repositories"),`<div class="card ics">
  ${navRow("browseModules(-1)",sq("puzzle",COLOURS.indigo),t("Community Modules"))}
  ${mods.repos.map((u,i)=>navRow(`browseModules(${i})`,sq("layers",COLOURS.orange),esc(new URL(u).hostname))).join("")}
  ${navRow("moduleAddress(true)",sq("plus",COLOURS.blue),t("Add repository"))}</div>`);
async function browseModules(i) {
  const url=mods.repos[i], p={kind:"catalogue",url};
  push(p);
  const r=await moduleCall("catalog",{url});
  p.rows=r?.items||[]; render();
}
VIEWS.catalogue=p=>pageHtml(p.url?t("Module repositories"):t("Community Modules"),`<div class="card ics">${p.rows?.map((m,i)=>navRow(`reviewModule(cur().rows[${i}])`,sq("puzzle",COLOURS.indigo),esc(m.name),t("Add"))).join("")||`<div class="empty">${p.rows?t("No modules available."):t("Checking…")}</div>`}</div>
  ${p.url?`<div class="btns"><button class="btn sec" onclick="forgetRepository()">${t("Remove")}</button></div>`:""}`);
function forgetRepository(){
  const value=cur().url;
  ask({title:t("Remove"),message:value,ok:t("Remove"),danger:true,run:async()=>{if(await moduleCall("forget",{value}))goBack();}});
}
function risks(r) {
  const m=r.manifest, high=[], regular=[];
  for(const k of ["certificate","pairing","apps"]){
    if(m.requests?.includes(k))high.push(moduleLabels()[k]+" · "+t("Can request a transfer to another app."));
  }
  if(!r.key)high.push(t("Unsigned. The author cannot be verified. Manual updates only."));
  if(m.destination)high.push(t("Can send an IPA to another app.")+" "+m.destination.scheme+"://");
  if(r.sandbox)high.push(t("Runs a calculation in an isolated worker."));
  const fields=new Set(r.controls.flatMap(c=>c.choices.flatMap(v=>Object.keys(v.changes))));
  for(const k of m.runtime?.outputs||[])fields.add(k);
  for(const k of fields) high.push(t("Can request changes to {0}.",moduleLabels()[k]));
  if(m.sources)regular.push(t("Can request to add sources.")+" "+m.sources.join(" · "));
  for(const host of new Set((m.featured||[]).filter(x=>x.account).map(x=>new URL(x.ipa).hostname)))
    high.push(t("Provider sign-in")+" · "+host);
  if(m.featured)regular.push(t("Can offer apps for installation."));
  if(m.news)regular.push(t("Can publish news."));
  if(m.folder)regular.push(t("Can group apps in My Apps."));
  if(m.language)regular.push(t("Can translate navigation labels."));
  if(m.commands)regular.push(t("Can add Shortcut commands."));
  if(m.updateURL)regular.push(t("Checks for updates at {0}.",new URL(m.updateURL).hostname));
  return high.concat(regular).map((v,i)=>`<li class="${i<high.length?"mhigh":""}">${esc(v)}</li>`).join("");
}
function detailHtml(r) {
  const m=r.manifest;
  return `<div class="mbox"><div class="mmeta">${moduleIcon(m)}<div>${modTitle(r)} · ${ver(m.version)}
    <div class="muted small">${esc(m.author)}</div></div></div><div class="linkurl">${esc(m.id)}</div>
    <ul class="mrisks">${risks(r)}</ul>${r.key?`<div class="linkurl">SHA-256 · ${esc(r.key)}</div>`:""}</div>`;
}
function moduleDetails(id){
  const r=moduleById(id),a={title:t("Permissions"),html:detailHtml(r)};
  if(r.manifest.requests?.length&&!r.revoked)ask({...a,ok:t("Revoke access"),danger:true,run:()=>moduleCall("revoke",{id,value:true})});
  else inform(a);
}
async function reviewModule(args,next) {
  const response=await moduleCall("preview",args);
  if(!response)return;
  const {preview:r,token,update}=response;
  ask({title:update?t("Update"):t("Add module"),html:detailHtml(r),ok:update?t("Update"):t("Add"),run:async()=>{
    if(await moduleCall("commit",{token})){
      if(next)next();else if(cur().kind!=="module")push({kind:"module",id:r.manifest.id});
    }
  }});
}
function moduleSteps(steps) {
  const next=async()=>{
    if(!steps.length)return;
    const [key,val]=Object.entries(steps.shift())[0];
    if(key==="module")return reviewModule({url:val},next);
    if(key==="source"){
      const result=await actShown("source_add",{url:val});
      if(result.ok) {await loadCatalog();next();}
    }else if(key==="command"){
      const r=moduleById(val[0]);
      if(hasFeature(r,"commands") && Object.hasOwn(r.manifest.commands,val[1])){
        const action=r.manifest.commands[val[1]];
        if(action==="run")await runModuleCommand(val[0],val[1]);else moduleFeature(val[0],action);
      }
      else toast(t("Module disabled."),true);
    }else await actShown("link",{window:WINDOW,link:{kind:key,parts:[val]}});
  };
  ask({title:t("Review actions"),html:`<div class="mbox">${steps.map(x=>`<div class="linkurl">${esc(Object.keys(x)[0])} · ${esc(String(Object.values(x)[0]))}</div>`).join("")}</div>`,ok:t("Continue"),run:next});
}
function moduleFeature(id,k) {
  const r=moduleById(id);
  if(k==="settings")return push({kind:"module",id});
  if(!hasFeature(r,k)||k==="requests"&&r.revoked)return;
  const m=r.manifest;
  if(k==="sources")return ask({title:t("Add sources"),html:`<div class="linkurl">${m.sources.map(esc).join("<br>")}</div>`,ok:t("Add"),run:()=>actShown("sources_import",{urls:m.sources})});
  if(k==="requests")return modulePick(t("App access"),m.requests.map(kind=>({name:moduleLabels()[kind],run:()=>pickRecipient(id,kind)})));
  if(k==="news")return modulePick(m.name,m.news.map(n=>({name:n.title,run:()=>inform({title:n.title,html:`<div class="mbox">${esc(n.body)}</div>`})})));
  if(k==="folder")return modulePick(m.name,folderApps(m).map(a=>({name:a.name,icon:iconHtml(a),run:()=>push({kind:"installed",id:a.bundle_id})})));
  modulePick(m.name,moduleApps(r).map(a=>({name:a.name,icon:iconHtml(a),run:()=>openApp(a.key)})));
}
function pickRecipient(id,kind) {
  const scope=folderApps(moduleById(id).manifest).map(a=>a.bundle_id);
  modulePick(t("Choose a recipient"),(S.installed||[]).filter(a=>a.cert_serial).map(a=>({name:a.name,note:a.bundle_id,icon:iconHtml(a),
    run:()=>actShown("modules",{op:"transfer",id,kind,recipient:a.bundle_id,scope,rev:mods.rev})})));
}
function moduleLanguages(){
  return `<div class="card mgroup">${activeModules("language").map(r=>navRow(`moduleCall('language',{id:'${r.manifest.id}'})`,moduleIcon(r.manifest),esc(r.manifest.language.name),mods.language===r.manifest.id?ic("check"):"")).join("")}</div>`;
}
function moduleText(key) {
  if (!mods.language || !mods.enabled) return "";
  const r=moduleById(mods.language);
  return hasFeature(r,"language") ? r.manifest.language.strings[key] : "";
}
function moduleShortcuts(card,runLong) {
  return activeModules("commands").map(({manifest:m})=>Object.keys(m.commands).map(k=>card("mod-"+m.id+"-"+k,esc(m.name+" · "+k),esc(m.author),runLong("baristore module "+m.id+" "+k))).join("")).join("");
}
const folderApps=m=>(S.installed||[]).filter(a=>m.folder?.includes(a.ipa_id||a.original_id||a.bundle_id));
const moduleFolders=()=>activeModules("folder").map(({manifest:m})=>navRow(`moduleFeature('${m.id}','folder')`,moduleIcon(m),esc(t("In {0}",m.name)),folderApps(m).length)).join("");
const moduleNews=()=>activeModules("news").map(({manifest:m})=>`<div class="card ics mgroup">${navRow(`moduleFeature('${m.id}','news')`,moduleIcon(m),esc(m.name),m.news.length)}</div>`).join("");
const legacyOffer=(m,x,i)=>({key:"legacy:"+m.id+":"+i,module:m.id,ipa:x.ipa,name:x.name,category:x.category,versions:[]});
function moduleApps(r){
  const m=r.manifest;
  return m.featured.map((x,i)=>{
    if(typeof x==="string")return catalogApp(x);
    if(x.bundleID)return r.offers.find(a=>a.bundle_id===x.bundleID);
    return legacyOffer(m,x,i);
  }).filter(Boolean);
}
let catalogCache;
function catalogApps(){
  if(!mods.enabled)return C.apps;
  if(catalogCache?.base!==C.apps || catalogCache?.model!==mods){
    const extra=activeModules("featured").flatMap(r=>r.offers.concat(
      r.manifest.featured.flatMap((x,i)=>typeof x!=="string"&&!x.bundleID?[legacyOffer(r.manifest,x,i)]:[])));
    catalogCache={base:C.apps,model:mods,apps:extra.length?C.apps.concat(extra):C.apps};
  }
  return catalogCache.apps;
}
function moduleSourceRows(q){
  const list=activeModules("featured").filter(r=>r.manifest.name.toLowerCase().includes(q)||r.manifest.id.includes(q));
  return !list.length?"":lab(t("Module sources")+" · "+list.length)+`<div class="card ics">${list.map(r=>
    navRow(`push({kind:'modulesource',id:'${r.manifest.id}'})`,moduleIcon(r.manifest),esc(r.manifest.name),moduleApps(r).length)).join("")}</div>`;
}
VIEWS.modulesource=p=>{
  const r=moduleById(p.id);
  if(!hasFeature(r,"featured"))return pageHtml(t("Module sources"),foot(t("Module disabled.")));
  const apps=moduleApps(r);
  return pageHtml(r.manifest.name,lab(t("Module sources"))+`<div class="card">${apps.map(a=>lockup(a)).join("")||foot(t("No apps."))}</div>`);
};
function moduleOffer(a){
  ask({title:a.name,message:a.ipa,ok:t("Continue"),run:()=>{
    if(appOf(a.key)?.ipa===a.ipa)ipaFromLink(a.ipa);
  }});
}

function renameApp(){
  const p=cur(), o=p.opts;
  let name="";
  ask({title:t("Rename App"),html:`<input id="renameField" class="field" maxlength="80" value="${esc(o.rename||"")}" placeholder="${esc(pageApp(p).name)}">`,
    ok:t("Done"),check:()=>{name=document.getElementById("renameField").value.trim();return true;},
    run:()=>{o.rename=name;render();},other:o.rename?{label:t("Reset"),run:()=>{o.rename="";render();}}:null});
}
const moduleOrigin = app => app?.module ? app.key : "";
const moduleApplies = (r,app) => (!r.manifest.targets||r.manifest.targets.includes(app.bundle_id)) &&
  (!r.manifest.ownAppsOnly || (hasFeature(r,"featured") && r.offers.some(a=>a.key===moduleOrigin(app)&&a.bundle_id===app.bundle_id)));
function installGroups(p) {
  const original=pageApp(p)?.bundle_id;
  if(!original)return [];
  const matches=x=>!x.targets||x.targets.includes(original);
  return activeModules().filter(r=>r.settings.processor!==false&&moduleApplies(r,pageApp(p)))
    .map(r=>({r,fields:r.controls.filter(matches)})).filter(g=>g.fields.length);
}
function currentValues(p,r){
  const saved=p.moduleValues?.[r.manifest.id];
  return saved?.hash===r.hash && saved.original===pageApp(p)?.bundle_id ? saved.values : {};
}
function installSelection(p) {
  const selected=[];
  for(const {r,fields} of installGroups(p)){
    const values={}, saved=currentValues(p,r);
    for(const c of fields){
      const index=saved[c.id]??c.default;
      if(index)values[c.id]=index;
    }
    if(Object.keys(values).length)selected.push({id:r.manifest.id,values});
  }
  return selected;
}
function incompatible(selected){
  const used=new Set(),ids=selected.map(x=>x.id);
  for(const {id,values} of selected){
    const r=moduleById(id);
    if(!r||r.manifest.conflicts?.some(c=>ids.includes(c)))return true;
    for(const [field,index] of Object.entries(values)){
      const choice=r.controls.find(c=>c.id===field)?.choices[index-1];
      if(!choice)return true;
      for(const k of Object.keys(choice.changes)){
        if(used.has(k))return true;
        used.add(k);
      }
    }
  }
  return false;
}
function chooseModuleValue(id,field,value){
  const p=cur(),r=moduleById(id);
  if(!r)return;
  p.moduleValues??={};
  const previous=p.moduleValues[id];
  p.moduleValues[id]={hash:r.hash,original:pageApp(p).bundle_id,values:{...currentValues(p,r),[field]:value}};
  if(value && incompatible(installSelection(p))){
    p.moduleValues[id]=previous;
    inform({title:t("Incompatible modules"),message:t("Choose one processor for each option.")});
  }
  render();
}
function pickModuleValue(id,key){
  const field=moduleById(id).controls.find(c=>c.id===key);
  modulePick(field.title||moduleLabels()[key],[t("Off"),...field.choices.map(c=>c.label)]
    .map((name,index)=>({name,run:()=>chooseModuleValue(id,key,index)})));
}
function processorRows(p){
  return installGroups(p).map(({r,fields})=>{
    const m=r.manifest,values=currentValues(p,r);
    return `<div class="mheading">${moduleIcon(m)}<div class="ell">${modTitle(r)}</div></div><div class="card mcontrols">${fields.map(c=>{
      const title=esc(c.title||moduleLabels()[c.id]),index=values[c.id]??c.default;
      if(c.choices.length===1)return toggleRow("mod:install:"+m.id+":"+c.id,title,"",!!index,false);
      return navRow(`pickModuleValue('${m.id}','${c.id}')`,"",title,esc(c.choices[index-1]?.label||t("Off")));
    }).join("")}</div>`;
  }).join("");
}
async function runModuleCommand(id,command){
  const r=moduleById(id),revision=mods.rev;
  if(!hasFeature(r,"commands")||r.manifest.commands[command]!=="run")return;
  const result=await moduleProgram(id,0,{event:"command",command,preferences:r.preferences});
  if(mods.rev!==revision||typeof result?.message!=="string"||result.message.length>2000)
    return toast(t("Module stopped."),true);
  inform({title:r.manifest.name,html:`<div class="mbox">${esc(result.message)}</div>`});
}
// Code and data stay in a disposable worker. Only bounded JSON crosses this boundary.
async function moduleProgram(id,bits,input=null) {
  const data=await moduleCall("program",{id});
  if(!data)throw Error();
  const script=`onmessage=async e=>{try{
    const {instance}=await WebAssembly.instantiate(Uint8Array.from(atob(e.data.code),c=>c.charCodeAt(0)),{});
    if(!e.data.input)return postMessage(instance.exports.accept(e.data.bits)===1);
    const {memory,run}=instance.exports, bytes=new TextEncoder().encode(JSON.stringify(e.data.input));
    if(bytes.length>32768)throw Error();
    new Uint8Array(memory.buffer).set(bytes);
    const n=run(bytes.length);
    if(!Number.isInteger(n)||n<2||n>32768)throw Error();
    const out=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(new Uint8Array(memory.buffer,0,n)));
    postMessage(out&&typeof out==="object"&&!Array.isArray(out)?out:false);
  }catch{postMessage(false)}}`;
  const url=URL.createObjectURL(new Blob([script],{type:"text/javascript"}));
  let worker,timer;
  try{
    worker=new Worker(url);
    return await new Promise(resolve=>{
      timer=setTimeout(()=>resolve(false),1200);
      worker.onmessage=e=>resolve(input?e.data:e.data===true);
      worker.onerror=()=>resolve(false);
      worker.postMessage({code:data.program,bits,input});
    });
  }finally{clearTimeout(timer);worker?.terminate();URL.revokeObjectURL(url);}
}
function reviewInstall(app,o,then){
  const p=cur(), startRev=mods.rev;
  chooseSigner(app,async signer=>{
    const proceed=()=>{
      if(cur()!==p || o.processors.length && startRev!==mods.rev)return toast(t("Review the module changes again."),true);
      const memory=o.approval?.changes.increased_memory??o.increased_memory;
      if(memory && signer && signer!=="apple" && !S.setup.enterprise.find(c=>c.serial===signer)?.memory)
        return inform({title:t("Increased Memory Limit"),message:t("This profile does not allow Increased Memory Limit.")});
      then(signer);
    };
    if(!o.processors.length)return proceed();
    if(incompatible(o.processors))return inform({title:t("Incompatible modules")});
    const started=performance.now();
    for(const row of o.processors){
      const r=moduleById(row.id);
      if(!r.manifest.runtime)continue;
      const result=await moduleProgram(row.id,0,{event:"install",bundleID:app.bundle_id,
        version:app.versions?.[p.v]?.version||app.version||"",build:app.versions?.[p.v]?.channel||"",
        values:row.values,preferences:r.preferences,options:{removeExtensions:!!o.remove_extensions,increasedMemory:!!o.increased_memory}});
      if(!result?.changes||cur()!==p||startRev!==mods.rev||performance.now()-started>4000)
        return toast(t("Module stopped."),true);
      row.output=result.changes;
    }
    const plan=(await moduleCall("plan",{id:o.processors[0].id,selected:o.processors,original:app.bundle_id,origin:moduleOrigin(app)}))?.plan;
    if(!plan||cur()!==p)return;
    if(plan.rev!==startRev)return toast(t("Review the module changes again."),true);
    const {owners,changes}=plan;
    const describe=(v,k)=>k==="icon"?t("App icon"):typeof v==="boolean"?(v?t("On"):t("Off")):v||app.name;
    const detail=(k,v)=>{
      if(k==="build")return `<p>${esc(v.label)} · ${esc(v.host)}</p><div class="linkurl">SHA-256 · ${esc(v.sha256)}</div>`;
      if(typeof v==="object")return Object.entries(v).map(([name,value])=>
        `<p><bdi>${esc(name)}</bdi> → <bdi>${esc(typeof value==="boolean"?value?t("On"):t("Off"):value)}</bdi></p>`).join("");
      return `<p>${esc(describe(o[k],k))} → ${k==="icon"?moduleIcon(moduleById(owners[k]).manifest):esc(describe(v,k))}</p>`;
    };
    const html=`<div class="mbox">${Object.keys(changes).map(k=>`<div class="mpatch">
       <div class="muted small">${esc(moduleById(owners[k]).manifest.name)}</div>
       <b>${moduleLabels()[k]}</b>${detail(k,changes[k])}</div>`).join("")}</div>`;
    ask({title:t("Review overrides"),message:t("Your global settings will stay the same."),html,ok:t("Continue"),run:async()=>{
      try{
        for(const {id} of o.processors){
          if(moduleById(id).sandbox && !moduleById(id).manifest.runtime && !await moduleProgram(id,Number(!!o.remove_extensions)+2*Number(!!o.increased_memory)))throw Error();
        }
      }catch{return inform({title:t("Module stopped."),message:t("No changes were applied.")});}
      o.approval=plan;proceed();
    }});
  });
}
function moduleTargets(app){
  if(app?.versions?.some(v=>v.account))return [];
  const ids=new Set([...(S.installed||[]),...(S.device_apps||[])].flatMap(a=>[a.bundle_id,a.ipa_id||a.original_id]));
  return activeModules("destination").filter(r=>moduleApplies(r,app)).filter(({manifest:{destination:d}})=>
    (d.all||[]).every(x=>ids.has(x)) && (!d.any?.length||d.any.some(x=>ids.has(x))) && !(d.absent||[]).some(x=>ids.has(x)));
}
const installWith=m=>m.destination.mode==="to"?t("Install to {0}",m.name):t("Install with {0}",m.name);
function moduleInstallButton(targets,lc) {
  const solo=!lc&&targets.length===1;
  return `<button class="lclink" onclick="otherInstalls()">${solo?moduleIcon(targets[0].manifest):ic("box")}<span class="ell">${solo?esc(installWith(targets[0].manifest)):t("Other Installs")}</span></button>`;
}
function otherInstalls(){
  const p=cur(),a=pageApp(p);
  const rows=moduleTargets(a).map(({manifest:m})=>({name:installWith(m),icon:moduleIcon(m),run:()=>{
    const rev=mods.rev;
    ask({title:t("Send IPA?"),html:`<div class="mbox">${esc(a.name)} → ${esc(m.name)}<p>${esc(m.destination.scheme)}://</p></div>`,
      message:t("Another app can register the same URL scheme."),ok:t("Share"),run:()=>{
        const args={op:"handoff",id:m.id,rev,path:p.ipa?.path,key:p.key,version:p.v,offer:p.offer};
        if(p.ipa)actWithPip("lc","modules",args);else actShown("modules",args);
      }});
  }}));
  if(hasLiveContainer(a))rows.unshift({name:t("Install to LiveContainer"),icon:sq("box",COLOURS.blue),run:p.ipa?installLocalToLc:installToLc});
  if(rows.length===1)rows[0].run();else modulePick(t("Other Installs"),rows);
}
function moduleUpdates(){
  return activeModules().filter(r=>mods.updates[r.manifest.id]?.old===r.hash).map(r=>({...r,...mods.updates[r.manifest.id]}));
}
function moduleUpdateRows(){
  return moduleUpdates().map(r=>`<div class="li">${moduleIcon(r.manifest)}<div class="grow"><div class="b ell">${modTitle(r)}</div>
    <div class="muted small">${ver(r.manifest.version)} → ${ver(r.version)}</div></div>
    <button class="get" onclick="reviewModule({id:'${r.manifest.id}',url:moduleById('${r.manifest.id}').manifest.updateURL,hash:'${r.hash}'})">${t("Update")}</button></div>`).join("");
}
async function updateEverything(){
  haptic();
  if(moduleUpdates().some(r=>r.auto))await moduleCall("update_all");
  if(S.updates?.length)actShown("update_all",{offers:Object.fromEntries(S.updates.map(u=>[u.bundle_id,u.offer]))});
}
let supportList=null;
OPEN.donate=async p=>{
  p.period="month";
  const r=await moduleCall("supporters");
  supportList=r?.list||{};
  if(cur()===p)render();
};
function supporterRows(){
  const period=cur().period||"month", names=supportList?.[period]||[];
  return `<h2 class="sec">${t("Top supporters")}</h2><div class="seg mperiod">
    ${["month","all"].map(k=>`<button class="${period===k?"on":""}" aria-pressed="${period===k}" onclick="cur().period='${k}';render()">${k==="month"?t("This month"):t("All time")}</button>`).join("")}</div>
    <div class="card">${names.map((n,i)=>`<div class="li"><span class="mrnk ${i<3?"high":""}">${i+1}</span><bdi class="grow ell">${esc(n)}</bdi></div>`).join("")||
      `<div class="empty">${supportList?t("No public rankings yet."):t("Checking…")}</div>`}</div>`;
}
