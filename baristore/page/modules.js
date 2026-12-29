"use strict";
// Only host components render module data. No module supplies markup or event handlers.
const sameId = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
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
  libraries:t("Libraries"), keep_signature:t("Signature"), devices:t("Other devices"), documents:t("App documents"), requests:t("App access"), apps:t("My Apps"), pairing:t("Pairing"), certificate:t("Certificates")});
async function moduleCall(op, args={}, redraw=true) {
  // Packages may be big and the connection slow.
  return moduleAnswer(await act("modules", {op,...args}, false, ["preview","check","update_all"].includes(op) ? 900000 : undefined), redraw);
}
function moduleAnswer(r, redraw=true) {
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
const KIND_ICON = { tv: ["film", "slate"], mobile: ["phone", "blue"] };
const deviceIcon = d => sq(KIND_ICON[d.kind][0], COLOURS[KIND_ICON[d.kind][1]]);
const moduleDevices = id => (S.devices||[]).filter(d=>d.module===id);
const deviceOf = p => moduleDevices(p.module).find(d=>d.id===p.id);
const moduleSections = r => Object.keys(moduleLabels()).filter(k => hasFeature(r,k) && ["sources","news","featured","folder","requests"].includes(k) && !(k==="requests"&&r.revoked));
VIEWS.modules = () => pageHtml(t("Modules"), `<div class="card ics">
  ${toggleRow("mod:master", t("Enable modules"), mods.safe ? t("Safe Mode") : "", mods.enabled,false,sq("puzzle",COLOURS.indigo))}
  ${navRow("addModule()",sq("plus",COLOURS.blue),t("Add module"))}
  ${navRow("push({kind:'repositories'})",sq("layers",COLOURS.orange),t("Module repositories"))}</div>
  ${mods.items.length ? lab(t("Installed")) + `<div class="card ics">${mods.items.map(r=>navRow(`push({kind:'module',id:'${r.manifest.id}'})`,moduleIcon(r.manifest),modTitle(r),r.enabled && mods.enabled ? ver(r.manifest.version) : t("Off"))).join("")}</div>` : ""}
  ${mods.broken?.length ? lab(t("Not usable"))+`<div class="card ics">${mods.broken.map(b=>`<div class="li">${sq("warn",COLOURS.red)}<div class="grow"><div class="ell">${esc(b.id)}</div>
    <div class="muted small">${esc(tr(b.why))}</div></div><button class="get" onclick="removeModule('${b.id}')">${t("Remove")}</button></div>`).join("")}</div>`:""}
  ${foot(t("Turning modules off keeps your individual settings."))}`);
VIEWS.module = p => {
  const r = moduleById(p.id);
  if (!r) return pageHtml(t("Modules"),`<p class="foot">${t("No modules available.")}</p>`);
  const m = r.manifest, settings = Object.entries(r.settings), features = moduleSections(r);
  return pageHtml(t("Module settings"), `<div class="card ics">
    ${toggleRow("mod:toggle:"+m.id,modTitle(r),esc(m.author)+" · "+ver(m.version),r.enabled,false,moduleIcon(m))}
    ${navRow(`moduleDetails('${m.id}')`,sq("shield",COLOURS.green),t("Permissions"))}
    ${m.requests?.length&&r.revoked?toggleRow("mod:access:"+m.id,t("App access"),"",false,false,sq("shield",COLOURS.blue)):""}</div>
    ${m.featured?.some(x=>x.account)?`<div class="card">${navRow(`moduleCall('disconnect',{id:'${m.id}'})`,"",t("Disconnect provider"))}</div>`:""}
    ${settings.length ? lab(t("Settings"))+`<div class="card">${settings.map(([k,v])=>toggleRow("mod:setting:"+m.id+":"+k,moduleLabels()[k],"",v,false)).join("")}</div>`:""}
    ${m.preferences ? `<div class="card">${Object.entries(m.preferences).map(([k,v])=>typeof v.default==="boolean"
      ?toggleRow("mod:preference:"+m.id+":"+k,esc(v.title),"",r.preferences[k],false)
      :navRow(`choosePreference('${m.id}','${k}')`,"",esc(v.title),esc(r.preferences[k]))).join("")}</div>`:""}
    ${hasFeature(r,"commands") && Object.values(m.commands).includes("run") ? lab(t("Shortcuts"))+`<div class="card">${Object.keys(m.commands).filter(k=>m.commands[k]==="run").map(k=>navRow(`runModuleCommand('${m.id}','${k}')`,"",esc(k))).join("")}</div>`:""}
    ${m.commands||m.devices ? (hasFeature(r,"commands") && Object.values(m.commands).includes("run")?"":lab(t("Shortcuts")))+`<div class="card">${toggleRow("mod:unasked:"+m.id,t("Run without asking"),t("Shortcuts use this module with no question."),!!r.unasked,false)}</div>`:""}
    ${features.length ? lab(t("Actions"))+`<div class="card">${features.map(k=>navRow(`moduleFeature('${m.id}','${k}')`,"",moduleLabels()[k])).join("")}</div>`:""}
    ${deviceSection(r)}
    <div class="card ics mgroup">${m.updateURL ? navRow(`reviewModule({id:'${m.id}',url:moduleById('${m.id}').manifest.updateURL})`,sq("update",COLOURS.blue),t("Update")):""}
    ${navRow(`removeModule('${m.id}')`,sq("trash",COLOURS.red),t("Remove module"))}</div>`);
};
function choosePreference(id,key) {
  const r=moduleById(id),pref=r.manifest.preferences[key],save=value=>moduleCall("preference",{id,key,value});
  if(pref.choices)return modulePick(pref.title,pref.choices.map(name=>({name,run:()=>save(name)})));
  let value;
  ask({title:pref.title,ok:t("Done"),html:`<input id="modpref" class="field" maxlength="4000" aria-label="${esc(pref.title)}" value="${esc(r.preferences[key])}">`,
    check:()=>{value=$("#modpref").value.trim();return true;},run:()=>save(value)});
}
function removeModule(id) {
  ask({title:t("Remove module"),message:t("Its paired devices are removed too. Installed apps stay."),ok:t("Remove"),danger:true,
    run:async()=>{const here=cur().kind==="module";if(await moduleCall("remove",{id},!here)&&here)goBack();}});
}
function modulePick(title, rows) {
  if(!rows.length) return inform({title,message:t("No apps.")});
  ask({title,picks:rows.map(x=>x.run),html:`<div class="signers mbox">${rows.map((x,i)=>`<button class="signer" onclick="picked(${i})">${x.icon||""}
    <div class="grow"><div class="b" dir="auto">${esc(x.name)}</div>${x.note?`<div class="small muted" dir="auto">${esc(x.note)}</div>`:""}</div>${chev()}</button>`).join("")}</div>`});
}
function addModule() {
  modulePick(t("Add module"),[
    {name:t("From URL"),icon:sq("link",COLOURS.blue),run:()=>moduleAddress(false)},
    {name:t("From Files"),note:".bsm",icon:sq("folder",COLOURS.indigo),run:()=>pickFile(".bsm,application/zip,application/octet-stream",async file=>{
      if(file.size>mods.most)return toast(t("This module is too big."),true);
      reviewModule({file});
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
VIEWS.catalogue=p=>pageHtml(p.url?t("Module repositories"):t("Community Modules"),`<div class="card ics">${p.rows?.map(catalogueRow).join("")||`<div class="empty">${p.rows?t("No modules available."):t("Checking…")}</div>`}</div>
  ${p.url?`<div class="btns"><button class="btn sec" onclick="forgetRepository()">${t("Remove")}</button></div>`:""}`);
/** A module of a repository: one that is here already opens its settings, where its update is too. */
function catalogueRow(m,i){
  const here=moduleById(m.id);
  return here?navRow(`push({kind:'module',id:'${m.id}'})`,moduleIcon(here.manifest),esc(m.name),t("Installed"))
    :navRow(`reviewModule(cur().rows[${i}])`,sq("puzzle",COLOURS.indigo),esc(m.name),t("Add"));
}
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
  if(m.runtime?.access?.includes("ipa"))high.push(t("Can change anything inside the apps you choose."));
  if(m.devices)high.push(t("Can ask to pair with other devices on your Wi-Fi and install apps on them."));
  if(m.runtime?.access?.includes("documents"))high.push(t("Can ask to read and change the documents of its apps."));
  if(m.appActions)regular.push(t("Can add buttons to its apps in My Apps."));
  for(const link of new Set((m.appActions||[]).filter(x=>x.open).map(x=>x.open)))regular.push(t("Can open its app with {0}",link));
  if(r.sandbox)high.push(t("Runs a calculation in an isolated worker."));
  const fields=new Set(r.controls.flatMap(c=>c.choices.flatMap(v=>Object.keys(v.changes))));
  for(const k of m.runtime?.outputs||[])fields.add(k);
  if(r.controls.some(c=>c.required))high.push(t("Some changes to its own apps are always on."));
  for(const k of fields) high.push(k==="keep_signature"?t("Can install apps as they are signed, without your Apple ID."):t("Can request changes to {0}.",moduleLabels()[k]));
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
  const slow=setTimeout(()=>toast(t("Checking…")),700);
  const response=args.file
    ?moduleAnswer(await timed(T+"/api/module",{method:"POST",body:args.file},120000).then(r=>r.json()).catch(()=>({ok:false,message:notAnswering()})))
    :await moduleCall("preview",args);
  clearTimeout(slow);
  if(!response)return;
  const {preview:r,token,update}=response;
  ask({title:update?t("Update"):t("Add module"),html:detailHtml(r),ok:update?t("Update"):t("Add"),cancel:()=>act("modules",{op:"drop"},false),run:async()=>{
    if(await moduleCall("commit",{token})){
      if(next)next();else if(cur().kind!=="module")push({kind:"module",id:r.manifest.id});
    }
  }});
}
/** `unasked`: a command a Shortcut runs, of a module the user let run without asking. */
function moduleSteps(steps, unasked) {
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
  if(unasked)return next();
  ask({title:t("Review actions"),html:`<div class="mbox">${steps.map(x=>`<div class="linkurl">${esc(Object.keys(x)[0])} · ${esc(String(Object.values(x)[0]))}</div>`).join("")}</div>`,ok:t("Continue"),run:next});
}
function moduleFeature(id,k) {
  const r=moduleById(id);
  if(k==="settings")return push({kind:"module",id});
  if(!hasFeature(r,k)||k==="requests"&&r.revoked)return;
  const m=r.manifest;
  if(k==="sources")return ask({title:t("Add sources"),html:`<div class="linkurl">${m.sources.map(esc).join("<br>")}</div>`,ok:t("Add"),run:()=>actShown("sources_import",{urls:m.sources})});
  if(k==="requests")return modulePick(t("App access"),m.requests.map(kind=>({name:moduleLabels()[kind],run:()=>pickRecipient(id,kind)})));
  push({kind:{news:"modnews",folder:"modfolder",featured:"modulesource"}[k],id});
}
/** In the place of a module's page: the module is off or gone, or the modules are still on their way. */
const noModule=()=>foot(mods.rev?t("Module disabled."):t("Loading…"));
VIEWS.modnews=p=>{
  const r=moduleById(p.id);
  if(!hasFeature(r,"news"))return pageHtml(t("News"),noModule());
  return pageHtml(r.manifest.name,`<div class="card">${batched(r.manifest.news,p,(n,i)=>`<button class="li tap" onclick="moduleStory(${i})"><div class="grow">
    <div class="b" dir="auto">${esc(n.title)}</div>${n.date?`<div class="small muted">${esc(newsDate(n.date))}</div>`:""}</div>${chev()}</button>`)}</div>`);
};
function moduleStory(i){
  const n=moduleById(cur().id).manifest.news[i];
  const story={title:n.title,html:`<div class="mbox" style="white-space:pre-line">${esc(n.body)}</div>`};
  if(n.url)ask({...story,ok:t("Open in Safari"),run:()=>openOut(n.url)});else inform(story);
}
function pickRecipient(id,kind) {
  const scope=folderApps(moduleById(id).manifest).map(a=>a.bundle_id);
  modulePick(t("Choose a recipient"),(S.installed||[]).filter(a=>a.cert_serial).map(a=>({name:a.name,note:a.bundle_id,icon:iconHtml(a),
    run:()=>actShown("modules",{op:"transfer",id,kind,recipient:a.bundle_id,scope,hash:moduleById(id).hash})})));
}
function moduleLanguages(){
  return `<div class="card mgroup">${activeModules("language").map(r=>navRow(`moduleCall('language',{id:'${r.manifest.id}'})`,moduleIcon(r.manifest),esc(r.manifest.language.name),mods.language===r.manifest.id?ic("check"):"")).join("")}</div>`;
}
function moduleText(key) {
  if (!mods.language || !mods.enabled) return "";
  const r=moduleById(mods.language);
  return hasFeature(r,"language") ? r.manifest.language.strings[key] : "";
}
function moduleShortcuts(card,runLong,long) {
  const refresh=activeModules().filter(r=>r.manifest.devices).map(({manifest:m,unasked})=>card("moddev-"+m.id,esc(m.name)+" · "+t("Refresh all"),
    long?t("Renews the apps on its devices, also while this device is locked."):t("Renews the apps on its devices."),runLong("baristore refresh "+m.id),
    unasked?"":t("Turn on Run without asking in the module's settings first."))).join("");
  return refresh+activeModules("commands").map(({manifest:m})=>Object.keys(m.commands).map(k=>card("mod-"+m.id+"-"+k,esc(m.name+" · "+k),esc(m.author),runLong("baristore module "+m.id+" "+k))).join("")).join("");
}
/** The identifier modules know an installed app by (modules.app_id). */
const moduleAppId=a=>a.options?.copy?"com.kdt."+a.options.copy:a.ipa_id||a.original_id||a.bundle_id;
const ownApp=(m,a)=>String(a.store_key||"").startsWith("module:"+m.id+":")||m.id in (a.modules?.packages||{});
const folderApps=m=>(S.installed||[]).filter(a=>m.folder===true
  ?ownApp(m,a)
  :m.folder?.some(id=>sameId(id,moduleAppId(a))));
/** The buttons modules put on an app they installed or changed (buttons.py): `device`, where it is when not here. */
const appButtons=(a,device=null)=>activeModules("appActions").filter(r=>(!device||r.manifest.id===device.module)&&ownApp(r.manifest,a))
  .flatMap(r=>r.manifest.appActions.filter(x=>(!device||!x.open)&&(!x.targets?.length||x.targets.some(id=>sameId(id,moduleAppId(a)))))
    .map(x=>({key:"mod:"+r.manifest.id+":"+x.id,name:x.title,note:r.manifest.name,icon:moduleIcon(r.manifest),
      run:()=>actShown("modules",{op:"app_action",id:r.manifest.id,button:x.id,bundle_id:a.bundle_id,device:device?.id||"",name:x.title})})));
const pressAppButton=(id,key)=>{const a=installedOf(id);if(a)appButtons(a).find(x=>x.key===key)?.run();};
/** They as rows of the app's page, each module's under its name. */
const appButtonRows=a=>{
  const all=appButtons(a);
  return [...new Set(all.map(x=>x.note))].map(name=>`${lab(`<bdi>${esc(name)}</bdi>`)}<div class="card ics">${all.filter(x=>x.note===name)
    .map(x=>navRow(`pressAppButton(cur().id,'${x.key}')`,x.icon,esc(x.name))).join("")}</div>`).join("");
};
const thin=row=>row.replace('class="li tap"','class="li tap thin"');
/** My Apps, under In LiveContainer: the apps of each module that lists some, and each device a module is paired with. */
const moduleFolders=()=>activeModules("folder").map(({manifest:m})=>thin(navRow(`moduleFeature('${m.id}','folder')`,moduleIcon(m),esc(t("Apps from {0}",m.name)),folderApps(m).length||""))).join("")
  +activeModules().flatMap(r=>moduleDevices(r.manifest.id)).filter(d=>d.on).map(d=>thin(navRow(openDevice(d),deviceIcon(d),`<bdi>${esc(d.name)}</bdi>`,d.apps.length||""))).join("");
const openDevice=d=>`push({kind:'moddevice',module:'${d.module}',id:'${d.id}'})`;
VIEWS.modfolder=p=>{
  const r=moduleById(p.id);
  if(!hasFeature(r,"folder"))return pageHtml(t("My Apps"),noModule());
  const apps=folderApps(r.manifest).sort((a,b)=>a.name.localeCompare(b.name));
  return pageHtml(t("Apps from {0}",r.manifest.name),`<div class="card apps mine">${batched(apps,p,a=>`<div class="li tap" data-id="${esc(a.bundle_id)}">${mineRow(a)}</div>`)||`<div class="empty">${t("No apps.")}</div>`}</div>
    ${apps.length?foot(t("Touch and hold an app for more.")):""}`);
};
/** The devices a module is paired with, and the ones it may pair with: its settings. */
function deviceSection(r){
  const m=r.manifest;
  if(!m.devices||!r.enabled||!mods.enabled)return "";
  return `${lab(t("Paired devices"))}<div class="card ics">${moduleDevices(m.id).map(d=>navRow(openDevice(d),deviceIcon(d),`<bdi>${esc(d.name)}</bdi>`,d.apps.length||"")).join("")}
    ${m.devices.map(kind=>navRow(`pairOther('${m.id}','${kind}')`,sq("plus",COLOURS.green),kind==="tv"?t("Pair an Apple TV"):t("Pair an iPhone or iPad"))).join("")}</div>
    ${foot(t("On the same Wi-Fi."))}`;
}
function pairOther(id,kind){
  ask({title:kind==="tv"?t("Pair an Apple TV"):t("Pair an iPhone or iPad"),ok:t("Continue"),
    message:kind==="tv"?t("On the Apple TV, open Settings › Remotes and Devices › Remote App and Devices and leave it open.")
      :t("On the other device, open Settings › Privacy & Security › Developer Mode and leave it open."),
    run:()=>actShown("modules",{op:"device_pair",id,kind})});
}
const deviceDo=(op,d,more={})=>actShown("modules",{op,id:d.module,device:d.id,name:d.name,...more});
VIEWS.moddevice=p=>{
  const d=deviceOf(p);
  if(!d)return pageHtml(t("Other devices"),foot(t("This device is no longer paired.")));
  const rows=batched(d.apps,p,(a,i)=>{
    const left=timeLeft(a.expires,false);
    return `<button class="li tap" data-app="${esc(a.bundle_id)}" onclick="deviceApp(this.dataset.app)">${ringIcon(a,left)}<div class="grow"><div class="b" dir="auto">${esc(a.name)}</div>
      <div class="ell muted small">${ver(a.version)}</div>${left?`<div class="left ${left.cls}">${left.short}</div>`:""}</div>${chev()}</button>`;
  });
  return pageHtml(d.name,`${d.on?"":`<div class="notice">${t("Not allowed. You can allow it in the module's settings.")}</div>`}
    <div class="card apps">${d.on&&d.apps.some(a=>!a.signed)?thin(navRow("deviceDo('device_refresh',deviceOf(cur()))",sq("refresh",COLOURS.green),t("Refresh all"))):""}${rows||`<div class="empty">${t("Install here from an app's Other Installs.")}</div>`}</div>
    ${foot(t("The device must be on, on the same Wi-Fi."))}
    <div class="card mgroup"><button class="li tap danger" onclick="forgetDevice()"><span class="grow t center">${t("Forget this device")}</span></button></div>`);
};
function deviceApp(id){
  const d=deviceOf(cur()),a=d?.apps.find(x=>x.bundle_id===id);
  if(!a||!d.on)return;
  const until=a.expires?t("Expires")+": "+dateText(a.expires,true):"";
  modulePick(a.name,[
    ...(a.signed?[]:[{name:t("Refresh"),note:until,icon:sq("refresh",COLOURS.green),run:()=>deviceDo("device_refresh",d,{name:a.name,bundle_id:id})}]),
    ...appButtons(a,d),
    {name:t("Delete app"),note:a.signed?until:"",icon:sq("trash",COLOURS.red),run:()=>ask({title:t("Delete {0}?",a.name),
      message:"It is removed from that device with its data.",ok:"Delete",danger:true,run:()=>deviceDo("device_remove",d,{name:a.name,bundle_id:id})})}]);
}
function forgetDevice(){
  const d=deviceOf(cur());
  if(d)ask({title:t("Forget this device"),message:t("Its apps stay until they expire."),ok:t("Forget"),danger:true,
    run:async()=>{if((await deviceDo("device_forget",d)).ok)goBack();}});
}
const moduleNews=()=>activeModules("news").map(({manifest:m})=>`<div class="card ics mgroup">${navRow(`moduleFeature('${m.id}','news')`,moduleIcon(m),esc(m.name),m.news.length)}</div>`).join("");
const legacyOffer=(m,x,i)=>({key:"legacy:"+m.id+":"+i,module:m.id,ipa:x.ipa,name:x.name,category:x.category,versions:[]});
/** The apps a module lists, put together once for each of its versions and each catalog (a module may list thousands). */
const listedApps=new WeakMap();
function moduleApps(r){
  const m=r.manifest, kept=listedApps.get(r);
  if(kept?.base===C.apps)return kept.apps;
  const own=new Map(r.offers.map(a=>[a.bundle_id,a])), all=new Map();
  if(m.featured.some(x=>typeof x==="string"))for(const a of C.apps){
    const id=String(a.bundle_id||"").toLowerCase();
    if(!all.has(id))all.set(id,a);
  }
  const apps=m.featured.map((x,i)=>typeof x==="string"?all.get(x.toLowerCase()):x.bundleID?own.get(x.bundleID):legacyOffer(m,x,i)).filter(Boolean);
  listedApps.set(r,{base:C.apps,apps});
  return apps;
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
  if(!hasFeature(r,"featured"))return pageHtml(t("Module sources"),noModule());
  const apps=moduleApps(r);
  return pageHtml(r.manifest.name,lab(t("Module sources"))+`<div class="card">${batched(apps,p,a=>lockup(a))||foot(t("No apps."))}</div>`);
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
const moduleMatches = (x,id) => !x.targets||x.targets.some(target=>sameId(target,id));
const moduleApplies = (r,app) => !!app && moduleMatches(r.manifest,app.bundle_id) &&
  (!r.manifest.ownAppsOnly || (hasFeature(r,"featured") && r.offers.some(a=>a.key===moduleOrigin(app)&&sameId(a.bundle_id,app.bundle_id))));
function installGroups(p) {
  const original=pageApp(p)?.bundle_id;
  if(!original)return [];
  return activeModules().filter(r=>r.settings.processor!==false&&moduleApplies(r,pageApp(p)))
    .map(r=>({r,fields:r.controls.filter(c=>moduleMatches(c,original))})).filter(g=>g.fields.length);
}
/** What is chosen of a module on this page: what was tapped here, else what the copy being replaced was installed with
 *  while the module's package is the same, else its defaults. */
function currentValues(p,r){
  const saved=p.moduleValues?.[r.manifest.id], app=pageApp(p);
  if(saved?.hash===r.hash && saved.original===app?.bundle_id)return saved.values;
  const c=app&&p.opts&&idChoice(app,p.opts), kept=c?.replace&&installedOf(c.id)?.modules;
  if(!kept?.packages||kept.packages[r.manifest.id]&&kept.packages[r.manifest.id]!==r.hash)return {};
  const row=kept.selected.find(x=>x.id===r.manifest.id);
  return {...Object.fromEntries(r.controls.map(x=>[x.id,0])),...row?.values};
}
/** What is chosen of one option: a module's own app may need it, which leaves no Off. */
const valueOf=(values,c)=>(values[c.id]??c.default)||(c.required?c.default:0);
function installSelection(p) {
  const selected=[];
  for(const {r,fields} of installGroups(p)){
    const values={}, saved=currentValues(p,r);
    for(const c of fields){
      const index=valueOf(saved,c);
      if(index)values[c.id]=index;
    }
    if(Object.keys(values).length)selected.push({id:r.manifest.id,values});
  }
  return selected;
}
const chosenChanges=(r,values)=>Object.entries(values).map(([field,index])=>r.controls.find(c=>c.id===field)?.choices[index-1]?.changes);
/** BariStore's own options the chosen modules see to themselves (their `handles`): not shown, nor used. */
const moduleHandles=selected=>new Set(selected.flatMap(x=>moduleById(x.id)?.manifest.runtime?.handles||[]));
/** Installed as it is signed: nothing is signed, so nothing about signing is asked. */
const asSigned=selected=>selected.some(({id,values})=>{const r=moduleById(id);return r&&chosenChanges(r,values).some(c=>c?.keep_signature);});
/** modules.merge, before the tap is taken: a file, a key or an option has one value, whoever asks for it. */
function incompatible(selected){
  const used=new Map(),ids=selected.map(x=>x.id),kinds=new Set();
  const clash=(key,name,value,id,alone)=>{
    const before=used.get(key), text=JSON.stringify(value);
    used.set(key,before||{name,text,id});
    return !!before && (alone || (before.name!==name ? before.id!==id : before.text!==text));
  };
  for(const {id,values} of selected){
    const r=moduleById(id);
    if(!r||r.manifest.conflicts?.some(c=>ids.includes(c)))return true;
    for(const changes of chosenChanges(r,values)){
      if(!changes)return true;
      for(const [k,v] of Object.entries(changes)){
        kinds.add(k);
        if(!["info","resources","libraries","entitlements"].includes(k)){
          if(clash(k,k,v,id,k==="icon"))return true;
          continue;
        }
        for(const [name,value] of Object.entries(v)){
          const own=k==="libraries"||k==="resources"&&typeof value==="object";
          if(clash(k+":"+(k==="info"?name.split("~")[0]:name.toLowerCase()),name,own?[id,name,value]:value,id))return true;
        }
      }
    }
  }
  const handled=new Map();
  for(const {id} of selected)for(const k of moduleById(id).manifest.runtime?.handles||[]){
    if(handled.has(k)||used.has(k)&&used.get(k).id!==id)return true;
    handled.set(k,id);
  }
  return kinds.has("keep_signature")&&[...kinds].some(k=>k!=="keep_signature"&&k!=="build");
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
    .map((name,index)=>({name,run:()=>chooseModuleValue(id,key,index)})).slice(field.required?1:0));
}
function processorRows(p){
  return installGroups(p).map(({r,fields})=>{
    const m=r.manifest,values=currentValues(p,r);
    return `<div class="mheading">${moduleIcon(m)}<div>${modTitle(r)}</div></div><div class="card mcontrols">${fields.map(c=>{
      const title=esc(c.title||moduleLabels()[c.id]),index=valueOf(values,c);
      if(c.choices.length===1)return toggleRow("mod:install:"+m.id+":"+c.id,title,c.required?t("Always on."):"",!!index,c.required);
      return navRow(`pickModuleValue('${m.id}','${c.id}')`,"",title,esc(c.choices[index-1]?.label||t("Off")));
    }).join("")}</div>`;
  }).join("");
}
async function runModuleCommand(id,command){
  const r=moduleById(id),revision=mods.rev;
  if(!hasFeature(r,"commands")||r.manifest.commands[command]!=="run")return;
  if(r.manifest.runtime.access?.length)return actShown("modules",{op:"command",id,command,name:r.manifest.name});
  const result=await moduleProgram(id,0,{event:"command",command,preferences:r.preferences});
  if(mods.rev!==revision||typeof result?.message!=="string")
    return toast(t("Module stopped."),true);
  inform({title:r.manifest.name,html:`<div class="mbox">${esc(result.message.slice(0,2000))}</div>`});
}
/** Code and data stay in a disposable worker, ended with its answer or after 10 seconds. Only bounded JSON crosses this
 *  boundary. Ending the worker does not stop a loop in WebKit: BariStore ends the page's process then (`stuck`). */
async function moduleProgram(id,bits,input=null) {
  const data=await moduleCall("program",{id});
  if(!data)throw Error();
  const script=`onmessage=async e=>{try{
    const text=atob(e.data.code),code=new Uint8Array(text.length);
    for(let i=0;i<code.length;i++)code[i]=text.charCodeAt(i);
    const {instance}=await WebAssembly.instantiate(code,{});
    if(!e.data.input)return postMessage(instance.exports.accept(e.data.bits)===1);
    const {memory,run}=instance.exports, bytes=new TextEncoder().encode(JSON.stringify(e.data.input));
    if(bytes.length>1<<20)throw Error();
    new Uint8Array(memory.buffer).set(bytes);
    const n=run(bytes.length);
    if(!Number.isInteger(n)||n<2||n>1<<20)throw Error();
    const out=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(new Uint8Array(memory.buffer,0,n)));
    postMessage(out&&typeof out==="object"&&!Array.isArray(out)?out:false);
  }catch{postMessage(false)}}`;
  const url=URL.createObjectURL(new Blob([script],{type:"text/javascript"}));
  let worker,timer;
  try{
    worker=new Worker(url);
    return await new Promise(resolve=>{
      timer=setTimeout(()=>{act("modules",{op:"stuck",id},false);resolve(false);},10000);
      worker.onmessage=e=>resolve(input?e.data:e.data===true);
      worker.onerror=()=>resolve(false);
      worker.postMessage({code:data.program,bits,input});
    });
  }finally{clearTimeout(timer);worker?.terminate();URL.revokeObjectURL(url);}
}
/** The program of a module at work in a task (programs.py): a worker of its own, one for each run (`S.program`). It has
 *  its memory and one door, `call`: a request BariStore's task answers, waited for. a-Shell loads the page again each
 *  time it comes in front: the program starts anew then, from the app as it was. The worker ends itself, its memory with
 *  it, once its work is done or BariStore says that its run is over (410); BariStore ends the page's process where one
 *  does not (programs.Run.let_go). `endProgram` is for a page that closes, or that BariStore answers no more. */
let runner=null;
const PROGRAM=`onmessage=async({data:{at,token,worker}})=>{
  const pack=(request,data)=>{
    const head=new TextEncoder().encode(JSON.stringify({...request,token,worker}));
    const out=new Uint8Array(4+head.length+(data?data.length:0));
    new DataView(out.buffer).setUint32(0,head.length,true);
    out.set(head,4);
    if(data)out.set(data,4+head.length);
    return out;
  };
  let n=0, over=false;
  const ask=(request,data)=>{
    n++;
    let body=pack({...request,n},data), lost=0;
    for(;;){
      const x=new XMLHttpRequest();
      try{
        x.open("POST",at,false);
        x.responseType="arraybuffer";
        x.send(body);
      }catch(e){
        if(++lost>20)throw e;
        for(const until=Date.now()+300;Date.now()<until;);
        continue;
      }
      if(x.status===202){body=pack({op:"wait",n});continue;}
      if(x.status===410){over=true;close();throw Error("over");}
      if(x.status!==200&&x.status!==409)throw Error("HTTP "+x.status);
      return {ok:x.status===200,bytes:new Uint8Array(x.response)};
    }
  };
  const read=bytes=>JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
  try{
    const start=ask({op:"start"});
    if(!start.ok)return;
    const at=4+new DataView(start.bytes.buffer).getUint32(0,true), given=start.bytes.slice(4,at);
    let code=start.bytes.subarray(at);
    start.bytes=null;
    let memory, answer=new Uint8Array(0);
    const call=(p,size,from,count)=>{
      let r;
      try{
        const request=read(new Uint8Array(memory.buffer,p>>>0,size>>>0).slice());
        if(typeof request.op!=="string"||["start","finish","wait"].includes(request.op))throw Error();
        r=ask(request,count?new Uint8Array(memory.buffer,from>>>0,count>>>0):null);
      }catch(e){
        if(over)throw e;
        r={ok:false,bytes:new TextEncoder().encode("Bad request.")};
      }
      answer=r.bytes;
      return r.ok?answer.length:-Math.max(1,answer.length);
    };
    const take=(p,size)=>{
      const part=answer.subarray(0,size>>>0);
      new Uint8Array(memory.buffer,p>>>0,part.length).set(part);
      answer=answer.subarray(part.length);
      return part.length;
    };
    const {instance}=await WebAssembly.instantiate(code,{baristore:{call,take}});
    code=null;
    memory=instance.exports.memory;
    new Uint8Array(memory.buffer).set(given);
    const size=instance.exports.run(given.length);
    if(!(size>=2&&size<=1<<20))throw Error("no answer");
    ask({op:"finish",output:read(new Uint8Array(memory.buffer,0,size).slice())});
  }catch(e){
    if(!over)try{ask({op:"finish",error:String(e&&e.message||e).slice(0,200)});}catch(_){}
  }
  close();
}`;
function endProgram(){
  if(!runner)return;
  runner.worker.terminate();
  URL.revokeObjectURL(runner.url);
  runner=null;
}
function followProgram(){
  const token=!closed&&S?.program||null;
  if((runner?.token||null)===token)return;
  if(runner){
    // The page's process may have to end with it: what is shown is kept.
    saveNav();
    keepLast();
    // Its worker hears that the run is over, and ends itself, at its next request: this is for one that asks nothing.
    const {worker,url}=runner;
    setTimeout(()=>worker.terminate(),5000);
    URL.revokeObjectURL(url);
    runner=null;
  }
  if(!token)return;
  const url=URL.createObjectURL(new Blob([PROGRAM],{type:"text/javascript"}));
  runner={token,url,worker:new Worker(url)};
  runner.worker.postMessage({at:location.origin+T+"/api/program",token,worker:[...crypto.getRandomValues(new Uint8Array(12))].map(v=>v.toString(16)).join("")});
}
/** The chosen modules' changes shown, and agreed to: `o.approval`, which BariStore checks again. */
async function reviewModules(app,o,then){
  const p=cur();
  if(!o.processors.length)return then();
  if(incompatible(o.processors))return inform({title:t("Incompatible modules")});
  const release=app.versions?.[p.v];
  for(const row of o.processors){
    const r=moduleById(row.id), m=r.manifest;
    if(m.runtime?.access?.length||!r.sandbox)continue;      // its program works in the task
    if(!m.runtime){
      if(!await moduleProgram(row.id,Number(!!o.remove_extensions)+2*Number(!!o.increased_memory)).catch(()=>false))
        return inform({title:t("Module stopped."),message:t("No changes were applied.")});
      continue;
    }
    const result=await moduleProgram(row.id,0,{event:"install",bundleID:app.bundle_id,version:release?.version||app.version||"",
      build:release?.channel||"",values:row.values,preferences:r.preferences,
      options:{removeExtensions:!!o.remove_extensions,increasedMemory:!!o.increased_memory}}).catch(()=>false);
    if(cur()!==p)return;
    if(!result?.changes)return toast(t("Module stopped."),true);
    row.output=result.changes;
  }
  const plan=(await moduleCall("plan",{id:o.processors[0].id,selected:o.processors,original:app.bundle_id,origin:moduleOrigin(app)}))?.plan;
  if(!plan||cur()!==p)return;
  const {owners,changes}=plan, by=id=>moduleById(id)?.manifest;
  const onOff=v=>typeof v==="boolean"?v?t("On"):t("Off"):typeof v==="string"?v:JSON.stringify(v);
  const row=(k,name,v)=>{
    if(k==="libraries")return `<p><bdi>${esc(name)}</bdi></p>`;
    if(k==="resources"&&typeof v==="object")return `<p><bdi>${esc(name)}</bdi></p>`;
    return `<p><bdi>${esc(name)}</bdi> → <bdi>${esc(onOff(v).slice(0,300))}</bdi></p>`;
  };
  const detail=(k,v)=>{
    if(k==="build")return `<p>${esc(v.label)} · ${esc(v.host)}</p><div class="linkurl">SHA-256 · ${esc(v.sha256)}</div>`;
    if(k==="keep_signature")return `<p>${t("Keeps its own signature. No refresh needed.")}</p>`;
    if(k==="icon")return `<p>${moduleIcon(by(owners[k]))}</p>`;
    if(typeof v==="object")return Object.entries(v).map(([name,value])=>row(k,name,value)).join("");
    return `<p>${esc(o[k]===undefined||o[k]===""?app.name:onOff(o[k]))} → ${esc(onOff(v))}</p>`;
  };
  const whose=k=>[...new Set(typeof owners[k]==="string"?[owners[k]]:Object.values(owners[k]))].map(id=>by(id)?.name).join(" · ");
  const part=(who,what,body)=>`<div class="mpatch"><div class="muted small">${esc(who)}</div><b>${what}</b>${body}</div>`;
  const html=`<div class="mbox">${plan.programs.map(id=>part(by(id).name,t("IPA processing"),`<p>${t("Changes the app before it is installed.")}</p>`)).join("")}
    ${Object.keys(changes).map(k=>part(whose(k),moduleLabels()[k],detail(k,changes[k]))).join("")}</div>`;
  ask({title:t("Review overrides"),message:t("Your global settings will stay the same."),html,ok:t("Continue"),run:()=>{
    if(cur()!==p)return toast(t("Review the module changes again."),true);
    o.approval=plan;then();
  }});
}
const moduleChanges=app=>activeModules().some(r=>r.manifest.id===app.module&&r.settings.processor!==false&&moduleApplies(r,app)&&
  r.controls.some(c=>moduleMatches(c,app.bundle_id)));
/** One app from several places, where a module that offers it changes it or its install: whose is installed is asked.
 *  Not where they only list it, nor for a copy that came from here. */
function askWhere(app,then){
  const p=cur(), at=app.versions?.[p.v]||app.versions?.[0], seen=new Set();
  const rows=!at||p.where||(S.installed||[]).some(i=>i.store_key===app.key)?[]:catalogApps().filter(a=>sameId(a.bundle_id,app.bundle_id))
    .flatMap(a=>a.versions.map((v,index)=>({a,v,index}))).filter(({a,v})=>{
      const key=a.key+" "+v.source_url, first=!seen.has(key);
      seen.add(key);
      return first && (v.platform||"")===(at.platform||"");
    });
  if(rows.length<2||!rows.some(x=>moduleChanges(x.a)))return then();
  const here=x=>x.a.key===app.key&&x.v.source_url===at.source_url;
  rows.sort((x,y)=>here(y)-here(x));
  modulePick(t("Install from where?"),rows.map(x=>({name:x.v.source,icon:x.a.module?moduleIcon(moduleById(x.a.module).manifest):sq("bag",COLOURS.yellow),
    note:[x.a.name,here(x)?at.version:x.v.version].filter(Boolean).join(" · "),run:()=>{
      if(!here(x))return push({...appPage(x.a.key,x.index,x.v.offer),where:true});
      p.where=true;then();
    }})));
}
function reviewInstall(app,o,then){
  const review=signer=>reviewModules(app,o,()=>{
    const memory=o.approval?.changes.increased_memory??o.increased_memory;
    if(memory && signer && signer!=="apple" && !S.setup.enterprise.find(c=>c.serial===signer)?.memory)
      return inform({title:t("Increased Memory Limit"),message:t("This profile does not allow Increased Memory Limit.")});
    then(signer);
  });
  askWhere(app,()=>asSigned(o.processors)?review(""):chooseSigner(app,review));
}
/** The app apart from how it is signed, for what signs it itself (LiveContainer, another app). */
function reviewShared(app,then){
  const o={processors:installSelection(cur())};
  askWhere(app,()=>reviewModules(app,o,()=>then(o.processors.length?o:{})));
}
function moduleTargets(app){
  if(app?.versions?.some(v=>v.account))return [];
  const ids=new Set([...(S.installed||[]).flatMap(a=>[a.bundle_id,moduleAppId(a)]),...(S.device_apps||[]).map(a=>a.bundle_id)].map(x=>String(x).toLowerCase()));
  const here=x=>ids.has(x.toLowerCase());
  return activeModules("destination").filter(r=>moduleApplies(r,app)).filter(({manifest:{destination:d}})=>
    (d.all||[]).every(here) && (!d.any?.length||d.any.some(here)) && !(d.absent||[]).some(here));
}
/** The other devices this app can go to. */
const appDevices=app=>app?.versions?.[cur().v]?.copy?[]:activeModules("devices").filter(r=>moduleApplies(r,app)).flatMap(r=>moduleDevices(r.manifest.id)).filter(d=>d.on&&(d.kind==="tv"||!forTv(app,cur())));
function installOnTv(){
  const tvs=appDevices(pageApp(cur())).filter(d=>d.kind==="tv");
  if(!tvs.length)return inform({title:t("Install on Apple TV"),message:t("Pair an Apple TV in a module's settings first.")});
  if(tvs.length===1)return installOnDevice(tvs[0]);
  modulePick(t("Install on Apple TV"),tvs.map(d=>({name:d.name,icon:deviceIcon(d),run:()=>installOnDevice(d)})));
}
function installOnDevice(d){
  const p=cur(),app=pageApp(p),o=installOpts(app,p);
  if(!o)return;
  reviewInstall(app,o,signer=>deviceDo("device_install",d,{name:app.name,signer,
    ...(p.ipa?{path:p.ipa.path,url:p.ipa.url||""}:{key:app.key,version:p.v,offer:p.offer}),...o}));
}
const installWith=m=>m.destination.mode==="to"?t("Install to {0}",m.name):t("Install with {0}",m.name);
function moduleInstallButton(targets,lc) {
  const solo=!lc&&targets.length===1&&!appDevices(pageApp(cur())).length;
  return `<button class="lclink" onclick="otherInstalls()">${solo?moduleIcon(targets[0].manifest):ic("box")}<span class="ell">${solo?esc(installWith(targets[0].manifest)):t("Other Installs")}</span></button>`;
}
function otherInstalls(){
  const p=cur(),a=pageApp(p);
  const rows=moduleTargets(a).map(({manifest:m,hash})=>({name:installWith(m),icon:moduleIcon(m),run:()=>reviewShared(a,more=>{
    ask({title:t("Send IPA?"),html:`<div class="mbox">${esc(a.name)} → ${esc(m.name)}<p>${esc(m.destination.scheme)}://</p></div>`,
      message:t("Another app can register the same URL scheme."),ok:t("Share"),run:()=>{
        const args={op:"handoff",id:m.id,hash,path:p.ipa?.path,key:p.key,version:p.v,offer:p.offer,...more};
        // BariStore hands over a file itself: it has to go on behind the app that opens.
        if(p.ipa||more.processors)actWithPip("lc","modules",args);else actShown("modules",args);
      }});
  })})).concat(appDevices(a).map(d=>({name:t("Install on {0}",d.name),icon:deviceIcon(d),run:()=>installOnDevice(d)})));
  if(hasLiveContainer(a))rows.unshift({name:t("Install to LiveContainer"),icon:sq("box",COLOURS.blue),run:p.ipa?installLocalToLc:installToLc});
  // The button names it when it is one app alone: a device is picked by its name.
  if(rows.length===1&&!appDevices(a).length)rows[0].run();else modulePick(t("Other Installs"),rows);
}
function moduleUpdates(){
  return activeModules().filter(r=>mods.updates[r.manifest.id]?.old===r.hash).map(r=>({...r,...mods.updates[r.manifest.id]}));
}
function moduleUpdateRows(){
  return moduleUpdates().map(r=>`<div class="li">${moduleIcon(r.manifest)}<div class="grow"><div class="b">${modTitle(r)}</div>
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
    <div class="card">${names.map((n,i)=>`<div class="li"><span class="mrnk ${i<3?"high":""}">${i+1}</span><span class="grow ell"><bdi>${n==="Anonymous"?t("Anonymous"):esc(n)}</bdi></span></div>`).join("")||
      `<div class="empty">${supportList?t("No public rankings yet."):t("Checking…")}</div>`}</div>`;
}
