import assert from "node:assert/strict";
import test from "node:test";
import {fixtureDocument} from "./trail-dom-fixture.mjs";
import {createScienceSettings} from "../src/trail/static/science-settings.js";

test("connected Orchard plane explicitly addresses the selected cube, with current HDU and numeric index unchanged",()=>{
 const doc=fixtureDocument("<html><body></body></html>");
 const task={id:"Orchard",adapter:"candiapl.cutout.v2"};
 const value={target:{id:"target",ra:57,dec:-50,width_arcsec:12,height_arcsec:12},imageSelection:{hdu:0,plane:1}};
 const editor=createScienceSettings({document:doc,task,value,connected:new Set(["imageFile"])});
 doc.body.append(editor.element);
 const ctrl=doc.querySelectorAll("input").find(i=>i.getAttribute("aria-label")==="Orchard Plane in connected FITS (optional, 0-based)");
 assert.ok(ctrl);
 const help=doc.querySelectorAll("small").find(e=>e.id===ctrl.getAttribute("aria-describedby"));
 assert.equal(help.textContent,"For a selected range, the first retained plane is 0.");
 assert.deepEqual(editor.read().imageSelection,{hdu:0,plane:1});
 ctrl.value="0";assert.deepEqual(editor.read().imageSelection,{hdu:0,plane:0});
 ctrl.value="";assert.deepEqual(editor.read().imageSelection,{hdu:0});
 ctrl.value="1.5";assert.throws(()=>editor.read(),/whole number/);
 const manual=createScienceSettings({document:doc,task:{...task,id:"Manual"},connected:new Set(["targetTable"]),value:{...value,targetColumns:{ra:"ra",dec:"dec"},cutout:{images:[{id:"img",type:"fits",path:"/arc/home/fixture/cube.fits",plane:4}]} }});
 assert.ok(manual.element.querySelectorAll("input").find(i=>i.getAttribute("aria-label")==="Manual Cube plane (optional, zero-based)"));
});
