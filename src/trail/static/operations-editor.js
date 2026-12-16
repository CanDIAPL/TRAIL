import {button, element, icon} from "./ui.js";
const kinds = [["cast","Convert type"], ["trim","Trim text"], ["scale","Multiply"], ["offset","Add"], ["fits-reference","FITS reference"]];
const types = [["number","Number"],["float32","Float32"],["float64","Float64"],["integer","Integer"],["string","Text"],["boolean","Boolean"]];
const blank = () => ({op:"cast", to:"number", path:[]});
const clone = data => JSON.parse(JSON.stringify(data));

export function parseOperationPath(value) {
  const t = value.trim();
  if (!t) return [];
  if (t.startsWith("[")) {
    const parts = JSON.parse(t);
    if (!Array.isArray(parts) || parts.length > 128 || parts.some(p => typeof p !== "string" && (!Number.isSafeInteger(p) || p < 0))) throw Error("Use field names or array indexes.");
    return parts;
  }
  const parts = t.split(".");
  if (parts.length > 128 || parts.some(p => !p || p.trim() !== p)) throw Error("Use a path such as image.data, or leave it blank for the whole value.");
  return parts;
}
export function printOperationPath(path = []) {
  if (!path.length) return "";
  return path.every(p => typeof p === "string" && p && !p.includes(".") && p.trim() === p && !p.startsWith("[")) ? path.join(".") : JSON.stringify(path);
}
export function operationPlan(stages, execution) {
  if (!["inline","per-slice"].includes(execution)) throw Error("Choose where the operations run.");
  if (!stages.length || stages.some(s => !s.length)) throw Error("Add at least one operation to each stage.");
  if (stages.length > 128 || stages.reduce((n,s)=>n+s.length,0)>256) throw Error("Use at most 128 stages and 256 operations.");
  const unsupported = stages.findIndex(stage => stage.some(item => !kinds.some(([kind]) => item.op === kind)));
  if (unsupported !== -1) throw Error("Choose a supported operation in stage " + (unsupported + 1) + ".");
  return {kind:"operations",version:1,execution,stages:clone(stages)};
}
export function keepOperationsInViewport(panel, browser, anchor){
  const place = () => {
    const {innerWidth, innerHeight} = browser, margin = 12;
    const width = Math.max(0, Math.min(440, innerWidth - 2 * margin));
    panel.style.width = width + "px";
    panel.style.maxHeight = Math.max(0, innerHeight - 2 * margin) + "px";
    panel.style.left = Math.max(margin, Math.min(innerWidth - width - margin, anchor.clientX + margin)) + "px";
    const height = panel.getBoundingClientRect().height;
    panel.style.top = Math.max(margin, Math.min(innerHeight - height - margin, anchor.clientY + margin)) + "px";
  };
  place();
  const observer = typeof browser.ResizeObserver === "function" ? new browser.ResizeObserver(place) : null;
  observer?.observe(panel);
  browser.addEventListener("resize", place);
  return () => {observer?.disconnect();browser.removeEventListener("resize", place);};
}
export function createOperationsEditor({document:doc, edge, labels, onSave, onRemove, onClose}) {
  const el=(tag,cls,text)=>element(tag,cls,text,doc);
  const btn=(text,symbol,cls)=>button(text,symbol,cls,doc);
  const panel=el("section","conversion-prompt operations-prompt");
  panel.setAttribute("role","dialog"); panel.setAttribute("aria-modal","false"); panel.setAttribute("aria-labelledby","operations-prompt-title");
  const heading=el("div","conversion-prompt-heading"), title=el("h2","","Connection operations");
  title.id="operations-prompt-title";
  const small=(symbol,label,act,disabled=false)=>{
    const b=btn("",symbol.startsWith("chevron-")?"chevron":symbol,"icon-button ghost "+(symbol==="chevron-up"?"operations-up":"")); b.type="button"; b.title=label; b.setAttribute("aria-label",label); b.disabled=disabled;
    b.addEventListener("click",act); return b;
  };
  const dismiss=small("close","Close operations",onClose);
  heading.append(title,dismiss);
  const flow=el("div","conversion-types"); flow.append(el("span","",labels.source),icon("arrow-right",doc),el("span","",labels.target));
  const choose=(options,value,aria)=>{
    const s=el("select"); s.setAttribute("aria-label",aria);
    for(const [key,name] of options){const o=el("option","",name);o.value=key;s.append(o);}
    s.value=value;return s;
  };
  const mode=choose([["inline","In receiving wrapper"],["per-slice","Separate step per slice"]],edge.conversion?.execution||"inline","Where operations run");
  const where=el("label","conversion-execution","Run");where.append(mode);
  const list=el("div","operations-stages"), err=el("p","connection-error");err.setAttribute("role","alert");err.hidden=true;
  let stages=(edge.conversion?.kind==="operations"?edge.conversion.stages:[]).map(group=>group.map(op=>({...op, pathText:printOperationPath(op.path)})));
  const showError=e=>{err.textContent=e.message;err.hidden=false;};
  const rowFocus=(stage,operation=0)=>"Stage "+(stage+1)+", operation "+(operation+1)+" type";
  const reorder=(from,to)=>{[stages[from],stages[to]]=[stages[to],stages[from]];render(rowFocus(to));};
  function render(focusLabel){
    list.replaceChildren();
    if (!stages.length) list.append(el("p","conversion-mode-help","Add a stage. Stages run in order; operations in one stage run together on separate fields."));
    stages.forEach((stage,i)=>{
      const card=el("section","operations-stage"), bar=el("div","operations-bar"), n=el("strong","", "Stage "+(i+1));
      bar.append(n,small("chevron-up","Move stage "+(i+1)+" up",()=>reorder(i,i-1),i===0),
        small("chevron-down","Move stage "+(i+1)+" down",()=>reorder(i,i+1),i===stages.length-1),
        small("trash","Remove stage "+(i+1),()=>{stages.splice(i,1);render(stages.length?rowFocus(Math.min(i,stages.length-1)):"add-stage");}));
      card.append(bar);
      stage.forEach((item,j)=>{
        const row=el("div","operations-row"), id="Stage "+(i+1)+", operation "+(j+1);
        const kind=choose(kinds,item.op,id+" type");
        kind.addEventListener("change",()=>{const keep=item.pathText; Object.keys(item).forEach(k=>delete item[k]);Object.assign(item,{op:kind.value,pathText:keep,...(kind.value==="cast"?{to:"number"}:kind.value==="scale"||kind.value==="offset"?{valueText:kind.value==="scale"?"1":"0"}:{})});render(id+" type");});
        const path=el("input");path.placeholder="Whole value";path.setAttribute("aria-label",id+" field path");path.value=item.pathText||"";path.addEventListener("input",()=>{item.pathText=path.value;});
        const remove=small("trash","Remove "+id.toLowerCase(),()=>{stage.splice(j,1);if(!stage.length)stages.splice(i,1);render(stage.length?rowFocus(i,Math.min(j,stage.length-1)):stages.length?rowFocus(Math.min(i,stages.length-1)):"add-stage");});
        row.append(kind);
        if(item.op==="cast"){
          const t=choose(types,item.dtype||item.to||"number",id+" target type");
          t.addEventListener("change",()=>{delete item.dtype;delete item.rounding;item.to=t.value;if(t.value.startsWith("float")){item.dtype=t.value;item.to="number";}render(id+" target type");});row.append(t);
          if(item.to==="integer"){const label=el("label","operations-rounding"), c=el("input");c.type="checkbox";c.checked=item.rounding==="truncate";c.setAttribute("aria-label",id+" truncate decimals");c.addEventListener("change",()=>{if(c.checked)item.rounding="truncate";else delete item.rounding;});label.append(c,"Truncate decimals");row.append(label);}
        } else if (item.op==="scale"||item.op==="offset") {
          const v=el("input");v.type="number";v.step="any";v.value=item.valueText??String(item.value??(item.op==="scale"?1:0));v.setAttribute("aria-label",id+" amount");v.addEventListener("input",()=>{item.valueText=v.value;});row.append(v);
        }
        if(item.op==="fits-reference"){
          const hdu=el("input");hdu.placeholder="HDU (optional)";hdu.value=item.hduText??String(item.hdu??"");hdu.setAttribute("aria-label",id+" FITS HDU");hdu.addEventListener("input",()=>{item.hduText=hdu.value;});row.append(hdu,remove);
        } else row.append(path,remove);
        card.append(row);
      });
      const parallel=btn("Parallel operation","plus","ghost");parallel.addEventListener("click",()=>{stage.push(blank());render(rowFocus(i,stage.length-1));});card.append(parallel);list.append(card);
    });
    if(focusLabel==="add-stage") addStage.focus();
    else if(focusLabel)[...list.querySelectorAll("[aria-label]")].find(control=>control.getAttribute("aria-label")===focusLabel)?.focus();
  }
  const addStage=btn("Add stage","plus","ghost");addStage.addEventListener("click",()=>{stages.push([blank()]);render(rowFocus(stages.length-1));});
  const action=el("div","conversion-prompt-actions"), save=btn("Apply","check","primary");
  save.addEventListener("click",()=>{
    try{
      const clean=stages.map(s=>s.map(x=>{
        if(x.op==="fits-reference"){
          if(stages.length!==1||s.length!==1)throw Error("Use FITS reference by itself on a file connection.");
          const raw=String(x.hduText??x.hdu??"").trim(),y={op:x.op};
          if(raw){
            if(/^\d+$/.test(raw)){const hdu=Number(raw);if(!Number.isSafeInteger(hdu))throw Error("Enter a valid FITS HDU index.");y.hdu=hdu;}
            else {if(/^[+-]\d+$/.test(raw))throw Error("Use a nonnegative FITS HDU index or extension name.");y.hdu=raw;}
          }
          return y;
        }
        const y={op:x.op,path:parseOperationPath(x.pathText||"")};
        if(x.op==="cast"){y.to=x.to;if(x.dtype)y.dtype=x.dtype;if(x.rounding)y.rounding=x.rounding;}
        if(x.op==="scale"||x.op==="offset"){const raw=x.valueText??x.value;if(raw===""||raw===undefined||!Number.isFinite(Number(raw)))throw Error("Enter a finite amount.");y.value=Number(raw);}
        return y;
      }));
      onSave(operationPlan(clean,mode.value));
    }catch(e){showError(e);}
  });action.append(save);
  if(edge.conversion){const remove=btn("Remove stack","trash","ghost");remove.addEventListener("click",onRemove);action.append(remove);}
  panel.append(heading,flow,where,list,addStage,err,action);render();
  panel.addEventListener("keydown", e=>{if(e.key==="Escape"){e.stopPropagation();e.preventDefault();onClose();}});
  return {panel,focus:()=>dismiss.focus({preventScroll:true})};
}
