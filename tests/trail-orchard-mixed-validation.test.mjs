import assert from "node:assert/strict";
import test from "node:test";
import {fixtureDocument} from "./trail-dom-fixture.mjs";
import {createScienceSettings,validateScienceSettings} from "../src/trail/static/science-settings.js";

const orchard={id:"Orchard",adapter:"candiapl.cutout.v2"}, legacy={...orchard,adapter:"candiapl.cutout.v1"};
const target={id:"object",width_arcsec:12,height_arcsec:12}, table={ra:"alpha_deg",dec:"delta_deg"};
const image={id:"fixture",type:"fits",path:"/arc/home/fixture/cube.fits",hdu:0,plane:1};
const mixed={target,targetColumns:table,targetRow:0,cutout:{pixels:256,images:[image]}};
const manual={target:{...target,ra:57,dec:-50},cutout:mixed.cutout};

test("connected target table and manually configured FITS can be saved and read without invented coordinates",()=>{
 const doc=fixtureDocument("<html><body></body></html>");
 const bound=new Set(["targetTable"]);
 assert.deepEqual(validateScienceSettings(orchard,mixed,bound),mixed);
 const editor=createScienceSettings({document:doc,task:orchard,value:mixed,connected:bound,tableColumns:["alpha_deg","delta_deg"]});
 const out=editor.read();
 assert.deepEqual(out,mixed);
 assert.equal(Object.hasOwn(out.target,"ra"),false);
 assert.equal(Object.hasOwn(out.target,"dec"),false);
});

test("mixed input still requires a valid manually selected image and unambiguous table mapping",()=>{
 const bound=new Set(["targetTable"]);
 assert.throws(()=>validateScienceSettings(orchard,{...mixed,cutout:{pixels:256,images:[]}},bound),/needs a sky target and science image/);
 assert.throws(()=>validateScienceSettings(orchard,{...mixed,cutout:{pixels:256,images:[{...image,path:"image.fits"}]}},bound),/absolute \/arc\//);
 assert.throws(()=>validateScienceSettings(orchard,{...mixed,cutout:{pixels:256,images:[{...image,hdu:-1}]}},bound),/HDU/);
 assert.throws(()=>validateScienceSettings(orchard,{...mixed,target:{...target,ra:57}},bound),/connected table/);
 assert.throws(()=>validateScienceSettings(orchard,{...mixed,targetColumns:{ra:"alpha_deg",dec:"alpha_deg"}},bound),/distinct/);
});

test("two connected sources, connected image with manual coordinates, and legacy fully manual recipe stay distinct",()=>{
 const both={target,targetColumns:table,cutout:{pixels:256},imageSelection:{hdu:0,plane:1}};
 assert.deepEqual(validateScienceSettings(orchard,both,new Set(["targetTable","imageFile"])),both);
 assert.throws(()=>validateScienceSettings(orchard,{...both,cutout:mixed.cutout},new Set(["targetTable","imageFile"])),/connected image/);
 const selectedImage={target:manual.target,cutout:{pixels:256},imageSelection:{hdu:0}};
 assert.deepEqual(validateScienceSettings(orchard,selectedImage,new Set(["imageFile"])),selectedImage);
 assert.throws(()=>validateScienceSettings(orchard,{...selectedImage,target},new Set(["imageFile"])),/Right ascension/);
 assert.deepEqual(validateScienceSettings(legacy,manual),manual);
 assert.throws(()=>validateScienceSettings(legacy,{...manual,target}),/Right ascension/);
 assert.throws(()=>validateScienceSettings(orchard,manual,new Set()),/Connect a target table or scientific image/);
});
