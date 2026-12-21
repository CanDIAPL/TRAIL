import assert from 'node:assert/strict';
import test from 'node:test';
import {canonicalUnit, validFileSchema, fileSchemasCompatible, missingUnitPaths, recognizedFileFormat} from '../src/trail/static/scientific-contracts.js';
import {schemaValueMatches, schemasCompatible, validSchema} from '../src/trail/static/value-schema.js';
import {draftSamples, graphRequest, importDraft, inputMatches, resolveOutput} from '../src/trail/static/graph-model.js';
import {parseDimensions, createContractEditor, createFileStructureEditor} from '../src/trail/static/contract-editor.js';
import {createSourceManager, previewPaths} from '../src/trail/static/sources.js';
import {createPipelineLibrary, matchingLibraryOrigin} from '../src/trail/static/pipeline-library.js';
import {fixtureRuntime, fixtureDocument} from './trail-dom-fixture.mjs';

const fits = (units='Jy') => ({schemaVersion:1,format:'fits',hdus:[{selector:{name:'SCI'},kind:'image',data:{dtype:'float64',shape:[33,33],...(units?{units}:{})},header:{type:'object',properties:{CALIBRATED:{type:'boolean',const:true}},required:['CALIBRATED']}}]});
const labelled=(doc,label)=>doc.querySelectorAll('[aria-label]').find(node=>node.getAttribute('aria-label')===label);
const sourceId='source-'+ 'a'.repeat(24), id='12345678-1234-4234-8234-123456789abc';
const graph=()=>({id:'example',tasks:[{id:'data',adapter:'candiapl.source.v1',inputs:[],outputs:[{name:'value',type:'file',required:true,cardinality:'one'}]}],connections:[],externalInputs:[]});
const response=data=>({ok:true,status:200,json:async()=>data});

test('units never default to dimensionless and scale changes are incompatible',()=>{
  for(const value of [undefined,'','unknown','none','?','not applicable','not-applicable','Jy\u007f','x'.repeat(65)]) assert.equal(canonicalUnit(value),null);
  assert.equal(canonicalUnit('dimensionless'),'1'); assert.equal(canonicalUnit('Jansky'),'Jy');
  assert(schemasCompatible({type:'number',units:'Jansky'},{type:'number',units:'Jy'}));
  assert(!schemasCompatible({type:'number',units:'mJy'},{type:'number',units:'Jy'}));
  assert.equal(canonicalUnit('x'.repeat(64)),'x'.repeat(64));
});
test('numeric constants and file format recognition agree with the publication boundary',()=>{
  for(const schema of [{const:1},{enum:[1,2]},{enum:[true,1]}])assert(missingUnitPaths({name:'config',type:'object',nestedSchema:{type:'object',properties:{threshold:schema}}}).some(path=>path.endsWith('.threshold')));
  assert.deepEqual(missingUnitPaths({type:'boolean',nestedSchema:{const:true}}),[]);
  assert.equal(recognizedFileFormat({type:'file',mediaType:'Application/FITS; version=4'}),'fits');assert.equal(recognizedFileFormat({type:'file',semanticType:'science_hdf5_cube'}),'hdf5');assert.equal(recognizedFileFormat({type:'object',mediaType:'application/fits'}),null);
});
test('constant booleans, numeric bounds and choices use JSON value semantics',()=>{
  for(const value of [1,false,null]) assert(!schemaValueMatches(value,{type:['boolean','null'],const:true}));
  assert(schemaValueMatches(true,{type:'boolean',const:true}));
  assert(!validSchema({enum:[1,1.0]})); assert(validSchema({enum:[1,true]}));
  assert(schemaValueMatches(3,{type:'number',minimum:1,maximum:4}));
  assert(!schemaValueMatches(5,{type:'number',minimum:1,maximum:4}));
  assert(!inputMatches(null,{type:'boolean',nullable:true,nestedSchema:{type:'boolean',const:true}}));
});
test('array units reach numeric leaves and projections without leaking into object properties',()=>{
  const port={name:'values',type:'array',units:'Jy',nestedSchema:{type:'array',items:{type:'number'}}};
  assert.deepEqual(missingUnitPaths(port),[]);
  assert.equal(resolveOutput(port,{task:'data',output:'values',path:[0]}).port.units,'Jy');
  port.nestedSchema.items={type:'object',properties:{mass:{type:'number'}}};
  assert(missingUnitPaths(port).some(path=>path.endsWith('.mass')));
  assert.equal(resolveOutput(port,{task:'data',output:'values',path:[0,'mass']}).port.units,undefined);
});
test('file structures compare physical guarantees including exact header values',()=>{
  const source=fits(), target=fits(); target.hdus[0].data.shape=[null,{minimum:1,maximum:4096}];
  assert(validFileSchema(source,validSchema)); assert(fileSchemasCompatible(source,target,schemasCompatible));
  target.hdus[0].header.properties.CALIBRATED.const=false;
  assert(!fileSchemasCompatible(source,target,schemasCompatible));
  assert(!validFileSchema({schemaVersion:1,format:'hdf5',datasets:[{path:'/a/../b',data:{dtype:'float32',shape:[1]}}]},validSchema));
  assert.deepEqual(parseDimensions('33 × 1..4096 × *'),[33,{minimum:1,maximum:4096},null]);
  assert.throws(()=>parseDimensions('33 × -2'));
});
test('public graph requests never include the private sample bindings',()=>{
  const pipeline=graph(), samples={data:{sourceId,label:'Owned science image'}};
  assert.deepEqual(draftSamples(pipeline,samples),samples);
  const document={...graphRequest(pipeline),configuration:{parameters:{},inputs:{}},samples};
  assert.deepEqual(importDraft(document).samples,samples);
  assert.equal(graphRequest(importDraft(document).graph).samples,undefined);
  assert.throws(()=>draftSamples(pipeline,{data:{sourceId,label:'image',bearerToken:'not-real'}}));
});
test('sample paths distinguish observed first edges from declared downstream contracts and stop at failures',()=>{
  const pipeline={...graph(),tasks:[...graph().tasks,{id:'first'},{id:'second'},{id:'third'}],connections:[
    {from:{task:'data',output:'value'},to:{task:'first',input:'image'}},
    {from:{task:'first',output:'value'},to:{task:'second',input:'image'}},
    {from:{task:'second',output:'value'},to:{task:'third',input:'image'}}]};
  const preview=previewPaths(pipeline,'data',{'data:value>first:image':{status:'compatible',issues:[]}},{connections:[{index:0,compatible:true},{index:1,compatible:false,errors:[{code:'units_mismatch'}]},{index:2,compatible:true}]});
  assert.equal(preview.edges['data:value>first:image'].status,'observed');
  assert.equal(preview.edges['first:value>second:image'].status,'blocked');
  assert.equal(preview.edges['second:value>third:image'],undefined);
  assert.equal(previewPaths(graph(),'data',{}, {connections:[]}, 'unverified').nodes.data,'unverified');
  assert.equal(previewPaths(graph(),'data',{}, {connections:[]}, 'incompatible').nodes.data,'blocked');
});
test('value editor retains fixed booleans and nested units while editing a scientific property',()=>{
  const doc=fixtureDocument('<html><body></body></html>'); let changed;
  const editor=createContractEditor({document:doc,value:{type:'object',properties:{calibrated:{type:'boolean',const:true},flux:{type:'number',units:'Jy'}},required:['calibrated']},onChange:value=>changed=value}); doc.body.append(editor.element);
  const fixed=labelled(doc,'Value.calibrated fixed value'); fixed.value='false';fixed.dispatch('change');
  assert.equal(changed.properties.calibrated.const,false);assert.equal(changed.properties.flux.units,'Jy');
});
test('file editor exposes structure fields rather than requiring a JSON document',()=>{
  const doc=fixtureDocument('<html><body></body></html>'); const editor=createFileStructureEditor({document:doc,value:fits()});doc.body.append(editor.element);
  assert(labelled(doc,'SCI dimensions')); assert(labelled(doc,'SCI data units'));
  assert(doc.body.textContent.includes('Header requirements'));
});
test('a private save sends no client role or visibility and uses optimistic revisions',async()=>{
  const doc=fixtureDocument('<html><body></body></html>'),calls=[];
  const controller=createPipelineLibrary({document:doc,apiPath:'/api/pipeline-builder',getDocument:()=>({...graphRequest(graph()),configuration:{parameters:{},inputs:{}}}),onOpen(){},request:async(url,options)=>{calls.push({url,options});return{pipeline:{id,revision:calls.length,name:'example'}};}});
  await controller.save();await controller.save();
  assert.equal(calls[0].options.method,'POST');assert.equal(calls[1].options.method,'PUT');
  assert.equal(calls[1].options.body.expectedRevision,1);assert.equal(calls[0].options.body.visibility,undefined);assert.equal(calls[0].options.body.role,undefined);
});
test('run provenance allows declared input changes and rejects structural or fixed setting changes',()=>{
  const pipeline=graph(),document={...graphRequest(pipeline),configuration:{parameters:{data:{sourceId,calibrated:true}},inputs:{}}};
  const record={id,revision:3,contentHash:'a'.repeat(64),collection:'candiapl',document,inputs:[{binding:{kind:'source',taskId:'data'}}]};
  const slices=[{id:'target',parameters:{data:{sourceId:'source-'+'b'.repeat(24),calibrated:true}},inputs:{}}];
  assert.deepEqual(matchingLibraryOrigin(record,pipeline,slices),{id,revision:3,contentHash:'a'.repeat(64),collection:'candiapl'});
  assert.equal(matchingLibraryOrigin(record,{...pipeline,id:'changed'},slices),null);
  slices[0].parameters.data.calibrated=1;assert.equal(matchingLibraryOrigin(record,pipeline,slices),null);
});
test('public publication is explicit after a sanitized review, not a side effect of Save',async()=>{
  const doc=fixtureDocument('<html><body></body></html>'),calls=[];
  const document={...graphRequest(graph()),configuration:{parameters:{},inputs:{}}};
  const controller=createPipelineLibrary({document:doc,apiPath:'/api/pipeline-builder',getDocument:()=>document,onOpen(){},request:async(url,options)=>{calls.push({url,options});if(url.includes('?collection='))return{pipelines:[],capabilities:{canPublishCanDIAPL:false}};if(url.endsWith('/export'))return{document,reviewWarnings:['Private sources removed']};return{pipeline:{id,revision:1,name:'example'}};}});
  await controller.publish();assert.equal(calls.filter(call=>call.url.endsWith('/publish')).length,0);
  assert(doc.getElementById('pipeline-publish-heading'));assert(doc.body.textContent.includes('Private sources removed'));
  const choices=labelled(doc,'Public pipeline collection');assert.equal(choices.children.length,1);assert.equal(choices.children[0].value,'community');
});
test('an account reset discards a delayed private library result',async()=>{
  const doc=fixtureDocument('<html><body></body></html>');let finish;const delayed=new Promise(resolve=>finish=resolve);
  const controller=createPipelineLibrary({document:doc,apiPath:'/api/pipeline-builder',getDocument:()=>({}),onOpen(){},request:()=>delayed});
  const loading=controller.open();controller.reset();finish({pipelines:[{id,revision:1,name:'Private previous owner',inputs:[]}],capabilities:{}});await loading;
  assert(!doc.body.textContent.includes('Private previous owner'));assert.equal(controller.active(),null);
});
test('a new build invalidates a pending save without blocking the new private save',async()=>{
  const doc=fixtureDocument('<html><body></body></html>'),nextId='22345678-1234-4234-8234-123456789abc',calls=[];let finish;
  const pending=new Promise(resolve=>finish=resolve);let document={...graphRequest(graph()),configuration:{parameters:{},inputs:{}}};
  const controller=createPipelineLibrary({document:doc,apiPath:'/api/pipeline-builder',getDocument:()=>document,onOpen(){},request:async(url,options)=>{calls.push({url,options});if(calls.length===1)return pending;return{pipeline:{id:nextId,revision:calls.length-1,name:'new_build'}};}});
  const oldSave=controller.save();controller.newDocument();document={...document,pipeline:{...document.pipeline,id:'new_build'}};await controller.save();finish({pipeline:{id,revision:1,name:'old_build'}});await oldSave;
  assert.equal(controller.active().id,nextId);await controller.save();assert(calls.at(-1).url.endsWith(nextId));assert.equal(calls.at(-1).options.body.expectedRevision,1);
});
test('a library card does not silently open a newer private saved revision',async()=>{
  const runtime=fixtureRuntime('<html><body></body></html>',async()=>response({})),api='/api/pipeline-builder',calls=[];
  const savedDocument={...graphRequest(graph()),configuration:{parameters:{},inputs:{}}};
  const older={id,revision:1,name:'Orchard to AstroPhot',collection:'private',contentHash:'a'.repeat(64),owned:true,inputs:[],document:savedDocument};
  const newer={...older,revision:2,contentHash:'b'.repeat(64),document:{...savedDocument,pipeline:{...savedDocument.pipeline,description:'Saved elsewhere'}}};
  const originalCanvas={...savedDocument,pipeline:{...savedDocument.pipeline,id:'my_current_canvas'}};
  let canvas=originalCanvas,opened=0,listReads=0;
  try{
    const controller=createPipelineLibrary({document:runtime.doc,apiPath:api,getDocument:()=>canvas,
      onOpen(value){canvas=value;opened++;},request:async(url,options)=>{
        calls.push(url);assert(!options?.method||options.method==='GET');
        if(url===api+'/pipelines?collection=mine&offset=0&limit=50'){
          const {document,...summary}=listReads++ ? newer : older;
          return {pipelines:[summary]};
        }
        // The other tab committed N+1 between the list and the private HEAD.
        // No archived revision read or write is available to this entry.
        if(url===api+'/pipelines/'+id)return {pipeline:newer};
        throw Error('Unexpected request '+url);
      }});
    await controller.open();
    const card=()=>runtime.doc.querySelector('.pipeline-library-card');
    const select=()=>card().querySelector('button').click();
    assert.match(card().textContent,/Revision 1/);
    select();await runtime.settle();await runtime.settle();
    assert.equal(opened,0,'a different private head must not replace the open canvas');
    assert.equal(canvas,originalCanvas);assert.equal(controller.active(),null);
    assert.match(runtime.doc.querySelector('.pipeline-library-dialog .inline-status').textContent,/Review and open the refreshed revision/);
    assert.match(card().textContent,/Revision 2/);
    select();await runtime.settle();await runtime.settle();
    assert.equal(opened,1);assert.equal(canvas,newer.document);
    assert.deepEqual(matchingLibraryOrigin(controller.active(),newer.document.pipeline,[{parameters:{},inputs:{}}]),
      {id,revision:2,collection:'private',contentHash:newer.contentHash});
    assert.deepEqual(calls,[api+'/pipelines?collection=mine&offset=0&limit=50',api+'/pipelines/'+id,
      api+'/pipelines?collection=mine&offset=0&limit=50',api+'/pipelines/'+id]);
  }finally{runtime.restore();}
});
test('a new build discards a pending library Open response',async()=>{
  const runtime=fixtureRuntime('<html><body></body></html>',async()=>response({}));let finish,opened=0;
  const pending=new Promise(resolve=>finish=resolve),document={...graphRequest(graph()),configuration:{parameters:{},inputs:{}}};
  try{
    const controller=createPipelineLibrary({document:runtime.doc,apiPath:'/api/pipeline-builder',getDocument:()=>document,onOpen(){opened++;},request:async url=>url.includes('?collection=')?{pipelines:[{id,revision:1,name:'Saved build',inputs:[]}],capabilities:{}}:pending});
    await controller.open();runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Open').click();controller.newDocument();finish({pipeline:{id,revision:1,name:'Saved build',document}});for(let i=0;i<3;i++)await runtime.settle();
    assert.equal(opened,0);assert.equal(controller.active(),null);
  }finally{runtime.restore();}
});
test('publication gives a template a readable name while retaining the reviewed build and exact revision',async()=>{
  const runtime=fixtureRuntime('<html><body></body></html>',async()=>response({})),calls=[];
  const document={...graphRequest(graph()),configuration:{parameters:{},inputs:{}}};let revision=0;
  try{
    const controller=createPipelineLibrary({document:runtime.doc,apiPath:'/api/pipeline-builder',getDocument:()=>document,onOpen(){},request:async(url,options)=>{
      calls.push({url,options});if(url.includes('?collection='))return{pipelines:[],capabilities:{canPublishCanDIAPL:true}};
      if(url.endsWith('/export'))return{document,reviewWarnings:[]};
      if(url.endsWith('/publish'))return{pipeline:{id,revision:++revision,collection:'candiapl',contentHash:'a'.repeat(64)},privateRevision:revision};
      return{pipeline:{id,revision:++revision,name:options.body.name,description:options.body.description,document,inputs:[]}};
    }});
    await controller.publish();labelled(runtime.doc,'Published pipeline name').value='AstroPhot pipeline';labelled(runtime.doc,'Public pipeline collection').value='candiapl';
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Publish').click();for(let i=0;i<4;i++)await runtime.settle();
    const rename=calls.find(call=>call.options?.method==='PUT');assert.equal(rename.options.body.name,'AstroPhot pipeline');assert.deepEqual(rename.options.body.document,document);
    const publication=calls.find(call=>call.url.endsWith('/publish'));assert.equal(publication.options.body.expectedRevision,2);assert.equal(publication.options.body.collection,'candiapl');
    await controller.save();assert.equal(calls.at(-1).options.body.name,'AstroPhot pipeline');assert.equal(calls.at(-1).options.body.expectedRevision,3);
  }finally{runtime.restore();}
});
test('URL source consumes the bearer once and sample binding contains only an owner handle',async()=>{
  const calls=[],bindings=[],state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{calls.push({url,options});if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});if(url.endsWith('/sources'))return response({source:{id:sourceId,label:'Remote image'}});if(url.endsWith('/inspect'))return response({source:{id:sourceId,label:'Remote image'},inspection:{format:'fits',hdus:[]},compatibility:{status:'not_checked',issues:[]},suggestedPort:{name:'value',type:'file'}});return response({path:'/arc',children:[]});});
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(state.graph.tasks[0],'sample');await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();
    const url=runtime.doc.querySelectorAll('input').find(node=>node.type==='url'),token=runtime.doc.querySelectorAll('input').find(node=>node.type==='password');url.value='https://data.example/science.fits';token.value='not-a-real-secret';
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Inspect URL').click();for(let i=0;i<4;i++)await runtime.settle();
    assert.equal(token.value,'');assert.equal(calls.filter(call=>call.options?.body?.includes?.('not-a-real-secret')).length,1);
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Keep test sample').click();
    assert.equal(bindings[0][2],'sample');assert.deepEqual(bindings[0][1],{sourceId,label:'Remote image'});
    assert.equal(calls.filter(call=>call.url.endsWith('/jobs')).length,0);
    assert(calls.filter(call=>call.options.method==='POST').every(call=>call.options.headers['X-CSRF-Token']==='csrf-test'));
  }finally{runtime.restore();}
});

test('source picker shows actionable SILKEN response text rather than an internal error code',async()=>{
  const bindings=[],state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const guidance='Connect the current SILKEN workspace before selecting data.';
  const runtime=fixtureRuntime('<html><body></body></html>',async url=>{
    if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/sources'))return {ok:false,status:503,json:async()=>({error:'source_runtime_unavailable',message:guidance})};
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(state.graph.tasks[0]);await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();
    runtime.doc.querySelectorAll('input').find(node=>node.type==='url').value='https://data.example/science.fits';
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Inspect URL').click();
    for(let i=0;i<4;i++)await runtime.settle();
    assert(runtime.doc.body.textContent.includes(guidance));
    assert(!runtime.doc.body.textContent.includes('source_runtime_unavailable'));
    assert.equal(bindings.length,0);
  }finally{runtime.restore();}
});

test('source inspection preserves a deliberately declared FITS cube unless the user opts into replacement', async()=>{
  const bindings=[], state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const task=state.graph.tasks[0];
  task.outputs[0]={...task.outputs[0],type:'file',semanticType:'cube',mediaType:'application/fits'};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/sources'))return response({source:{id:sourceId,label:'Synthetic FITS cube'}});
    if(url.endsWith('/inspect')){
      const requested=JSON.parse(options.body);
      assert.equal(requested.expectedPort.mediaType,'application/fits');
      assert.equal(requested.expectedPort.semanticType,'cube');
      return response({source:{id:sourceId,label:'Synthetic FITS cube'},inspection:{format:'fits',hdus:[]},compatibility:{status:'not_checked',issues:[]},suggestedPort:{name:'value',type:'file',mediaType:'application/fits'}});
    }
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(task);await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();
    runtime.doc.querySelectorAll('input').find(node=>node.type==='url').value='https://data.example/cube.fits';
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Inspect URL').click();
    for(let i=0;i<4;i++)await runtime.settle();
    const observed=runtime.doc.querySelectorAll('input').find(node=>node.type==='checkbox');
    assert.equal(observed.checked,false);
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Use for runs').click();
    assert.equal(bindings.length,1);
    assert.equal(bindings[0][3],null);
  }finally{runtime.restore();}
});

test('saved SILKEN workspace selection is carried through catalogue lookup and source creation',async()=>{
  const calls=[],state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    calls.push({url,options});
    if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.includes('/sources/catalog'))return response({workspaces:[{id:'workspace-1',label:'Galaxy field'}],items:[{catalogKey:'workspace-table:example',label:'Galaxy photometry',kind:'catalog-table',availability:'table'}]});
    if(url.endsWith('/sources'))return response({source:{id:sourceId,label:'Galaxy photometry'}});
    if(url.endsWith('/inspect'))return response({source:{id:sourceId,label:'Galaxy photometry'},inspection:{format:'json'},compatibility:{status:'not_checked',issues:[]}});
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind(){},onPreview(){}});
    controller.open(state.graph.tasks[0]);await runtime.settle();runtime.doc.querySelector('[data-tab="silken"]').click();for(let i=0;i<3;i++)await runtime.settle();
    const workspace=labelled(runtime.doc,'SILKEN saved workspace');workspace.value='workspace-1';workspace.dispatch('change');for(let i=0;i<3;i++)await runtime.settle();
    assert(calls.some(call=>call.url.endsWith('/sources/catalog?workspaceSessionId=workspace-1')));
    const choice=runtime.doc.querySelectorAll('button.source-catalogue-choice').find(node=>node.getAttribute('aria-label')==='Galaxy photometry');
    assert(choice,'the selected workspace exposes the named catalogue table');
    assert.equal(choice.getAttribute('aria-description'),'SILKEN');
    assert.equal(choice.querySelector('.source-provider')?.textContent,'SILKEN');
    choice.click();for(let i=0;i<3;i++)await runtime.settle();
    const creations=calls.filter(call=>call.url.endsWith('/sources')&&call.options.method==='POST');
    assert.equal(creations.length,1);
    assert.deepEqual(JSON.parse(creations[0].options.body),{kind:'catalog',catalogKey:'workspace-table:example',workspaceSessionId:'workspace-1'});
  }finally{runtime.restore();}
});

test('missing unit declarations require acknowledgement and adopt the new source snapshot',async()=>{
  const nextId='source-'+'b'.repeat(24),calls=[],bindings=[],state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    calls.push({url,options});if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/sources'))return response({source:{id:sourceId,label:'Image'}});
    if(url.endsWith('/units'))return response({source:{id:nextId,label:'Image'}});
    if(url.endsWith('/inspect')){const asserted=url.includes(nextId);return response({source:{id:asserted?nextId:sourceId,label:'Image'},inspection:{format:'fits',hdus:[{name:'SCI',data:{dtype:'float32',shape:[3,3],unitStatus:asserted?'asserted':'unknown',...(asserted?{units:'Jy'}:{})}}]},compatibility:{status:'not_checked',issues:[]},suggestedPort:{name:'value',type:'file',fileSchema:fits(asserted?'Jy':'')}});}
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(state.graph.tasks[0]);await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();runtime.doc.querySelectorAll('input').find(node=>node.type==='url').value='https://data.example/image.fits';
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Inspect URL').click();for(let i=0;i<4;i++)await runtime.settle();
    const unit=labelled(runtime.doc,'SCI declared units'),confirm=runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Confirm units');unit.value='Jy';unit.dispatch('input');assert.equal(confirm.disabled,true);
    const acknowledge=runtime.doc.querySelectorAll('label').find(node=>node.textContent==='I have checked these units').querySelector('input');acknowledge.checked=true;acknowledge.dispatch('change');assert.equal(confirm.disabled,false);confirm.click();for(let i=0;i<4;i++)await runtime.settle();
    assert.deepEqual(JSON.parse(calls.find(call=>call.url.endsWith('/units')).options.body),{acknowledged:true,units:[{path:['hdus',0,'data'],units:'Jy'}]});
    runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Use for runs').click();assert.equal(bindings[0][1].sourceId,nextId);assert.equal(calls.filter(call=>call.url.endsWith('/jobs')).length,0);
  }finally{runtime.restore();}
});

test('nullable scalar and vector table columns offer units while text vectors do not',async()=>{
  const state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url)=>{
    if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/sources'))return response({source:{id:sourceId,label:'Photometry'}});
    if(url.endsWith('/inspect'))return response({source:{id:sourceId,label:'Photometry'},inspection:{format:'table',columns:[{name:'flux',type:['null','number'],unitStatus:'unknown'},{name:'spectrum',type:['array','null'],items:{type:['null','number']},unitStatus:'unknown'},{name:'labels',type:'array',items:{type:'string'},unitStatus:'unknown'}]},compatibility:{status:'not_checked',issues:[]}});
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind(){},onPreview(){}});controller.open(state.graph.tasks[0]);await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();runtime.doc.querySelectorAll('input').find(node=>node.type==='url').value='https://data.example/photometry.json';runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Inspect URL').click();for(let i=0;i<4;i++)await runtime.settle();
    assert(labelled(runtime.doc,'flux declared units'));assert(labelled(runtime.doc,'spectrum declared units'));assert.equal(labelled(runtime.doc,'labels declared units'),undefined);
  }finally{runtime.restore();}
});

for(const verified of [true,false]) test('a bound source requires explicit units and compatible server readback ('+verified+')',async()=>{
  const calls=[],bindings=[],nextId='source-'+'c'.repeat(24),pipeline=graph();pipeline.tasks[0].outputs[0].fileSchema=fits();
  const state={ownerEpoch:1,revision:1,graph:pipeline,configuration:{parameters:{data:{sourceId}},inputs:{}},samples:{},baseTypes:[]};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    calls.push({url,options});if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/units'))return response({source:{id:nextId,label:'Image'}});
    if(url.endsWith('/inspect'))return response({source:{id:url.includes(nextId)?nextId:sourceId,label:'Image'},inspection:{format:'fits',hdus:[],unitDeclarationOptions:url.includes(nextId)?[]:[{path:['hdus',0,'header','CRVAL1'],label:'SCI.CRVAL1',expectedUnits:'deg'}]},compatibility:{status:verified&&url.includes(nextId)?'compatible':'unverified',issues:[]}});
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});controller.open(state.graph.tasks[0]);for(let i=0;i<4;i++)await runtime.settle();
    const unit=labelled(runtime.doc,'SCI.CRVAL1 · needs deg declared units');assert(unit);assert.equal(unit.value,'');
    assert.deepEqual(JSON.parse(calls.find(call=>call.url.endsWith('/inspect')).options.body).expectedPort,pipeline.tasks[0].outputs[0]);assert.equal(calls.filter(call=>call.url.endsWith('/units')).length,0);
    unit.value='deg';unit.dispatch('input');const acknowledge=runtime.doc.querySelectorAll('label').find(node=>node.textContent==='I have checked these units').querySelector('input');acknowledge.checked=true;acknowledge.dispatch('change');runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Confirm units').click();for(let i=0;i<4;i++)await runtime.settle();
    assert.deepEqual(JSON.parse(calls.find(call=>call.url.endsWith('/units')).options.body).units,[{path:['hdus',0,'header','CRVAL1'],units:'deg'}]);const use=runtime.doc.querySelectorAll('button').find(node=>node.textContent==='Use for runs'); assert.equal(bindings.length,0); assert.equal(state.configuration.parameters.data.sourceId,sourceId); assert.equal(state.revision,1); if(verified){assert.match(runtime.doc.querySelector('.inline-status').textContent,/Select Use for runs to bind the new private snapshot/); use.click();assert.equal(bindings[0][1].sourceId,nextId);}else{assert(use.hidden||use.disabled);use.click();assert.equal(bindings.length,0);assert.equal(state.configuration.parameters.data.sourceId,sourceId);assert(!calls.some(call=>call.url.endsWith('/jobs')));}
  }finally{runtime.restore();}
});

test('sample unit issues identify the selected FITS HDU and stay outside run configuration',async()=>{
  const pipeline=graph();pipeline.tasks[0].outputs[0].fileSchema={schemaVersion:1,format:'fits',hdus:[{selector:{index:4},kind:'image',data:{dtype:'float64',shape:[9,9],units:'1'}}]};
  const state={ownerEpoch:1,revision:1,graph:pipeline,configuration:{parameters:{},inputs:{}},samples:{data:{sourceId,label:'PSF sample'}},baseTypes:[]};
  let preview;const calls=[];
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    calls.push({url,options});if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/inspect'))return response({source:{id:sourceId,label:'PSF sample'},inspection:{format:'fits'},compatibility:{status:'unverified',issues:[{path:'fileSchema.hdus[0].data.units',code:'units_unknown',message:'The source does not declare unambiguous units required by this input.',unverified:true}]}});
    return response({});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind(){},onPreview:value=>preview=value});
    await controller.check(pipeline.tasks[0]);
    assert.equal(preview.nodes.data,'unverified');
    assert.match(preview.issues[0].message,/^HDU 4 units: The source/);
    assert.deepEqual(state.configuration,{parameters:{},inputs:{}});
    assert.equal(calls.filter(call=>call.url.endsWith('/jobs')).length,0);
    controller.open(pipeline.tasks[0],'sample');for(let i=0;i<4;i++)await runtime.settle();
    assert.match(runtime.doc.querySelector('.source-issues').textContent,/HDU 4 units:/);
  }finally{runtime.restore();}
});

test('owned sky snapshot displays exact selected degrees after picker reopen without binding',async()=>{
  const pipeline=graph(), state={ownerEpoch:1,revision:1,graph:pipeline,configuration:{parameters:{data:{sourceId}},inputs:{}},samples:{},baseTypes:[]};
  const bindings=[]; let selection={kind:'sky-region',ra:0,dec:-90,fov:.02,providerURL:'https://fixture.invalid/private'};
  const runtime=fixtureRuntime('<html><body></body></html>',async(url)=>{
    if(url.endsWith('/inspect'))return response({source:{id:sourceId,label:'Image',sourceSelection:selection},inspection:{format:'fits'},compatibility:{status:'compatible'}});
    return response({csrf_token:"fixture"});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    const reopen=async()=>{controller.open(state.graph.tasks[0]);for(let i=0;i<4;i++)await runtime.settle();return runtime.doc.querySelector('.source-result').textContent;};
    const exact=await reopen();
    assert.match(exact,/Sky region: RA 0°, Dec -90° · field of view 0.02°/);
    assert.doesNotMatch(exact,/fixture.invalid/);
    for(const next of [undefined,{kind:'sky-region',ra:'0',dec:-90,fov:.02},{kind:'sky-region',ra:360,dec:0,fov:.02}]){
      selection=next; assert.doesNotMatch(await reopen(),/Sky region:/);
    }
    selection={kind:'fits-plane-range-v1',start:0,stop:7,step:2};
    assert.match(await reopen(),/Spectral planes \[0, 7\).*stride 2/);
    assert.deepEqual(bindings,[]); assert.equal(state.revision,1); assert.equal(state.configuration.parameters.data.sourceId,sourceId);
  }finally{runtime.restore();}
});

test('opening a saved source announces readback then displays stale failure above the stable action',async()=>{
  const pipeline=graph(), state={ownerEpoch:1,revision:1,graph:pipeline,configuration:{parameters:{data:{sourceId}},inputs:{}},samples:{},baseTypes:[]};
  let release; const pending=new Promise(resolve=>release=resolve); const bindings=[];
  const runtime=fixtureRuntime('<html><body></body></html>',async(url)=>{
    if(url.endsWith('/inspect'))return pending;
    return response({csrf_token:'fixture'});
  });
  try {
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(state.graph.tasks[0]);for(let i=0;i<4;i++)await runtime.settle();
    const dialog=runtime.doc.querySelector('.source-dialog'), note=dialog.querySelector('[data-saved-source-status]');
    const use=dialog.querySelectorAll('button').find(node=>node.textContent==='Use for runs');
    assert.equal(note.textContent,'Checking saved source.');
    assert(use.disabled);
    release({ok:false,status:409,json:async()=>({message:'The selected source changed. Select it again before running.'})});
    for(let i=0;i<4;i++)await runtime.settle();
    assert.match(note.textContent,/source changed/);
    assert(dialog.children.indexOf(note)<dialog.children.indexOf(use.parentElement));
    assert(use.disabled); assert.equal(bindings.length,0); assert.equal(state.revision,1);
  } finally {runtime.restore();}
});

test('editing an inspected Data URL cannot bind the previous private file',async()=>{
  const addresses=[],bindings=[],state={ownerEpoch:1,revision:1,graph:graph(),configuration:{parameters:{},inputs:{}},samples:{},baseTypes:[]};
  const secondId='source-'+'2'.repeat(24);
  let finish;
  const runtime=fixtureRuntime('<html><body></body></html>',async(url,options)=>{
    if(url.endsWith('/session/identity'))return response({csrf_token:'csrf-test'});
    if(url.endsWith('/sources')){
      const body=JSON.parse(options.body);addresses.push(body.url);assert.equal(body.kind,'url');
      if(addresses.length===1)return response({source:{id:sourceId,label:'First file'}});
      return new Promise(resolve=>{finish=()=>resolve(response({source:{id:secondId,label:'Selected file'}}));});
    }
    if(url.endsWith('/inspect')){
      const id=url.includes(secondId)?secondId:sourceId;
      return response({source:{id,label:id===secondId?'Selected file':'First file'},inspection:{format:'fits',hdus:[]},compatibility:{status:'not_checked',issues:[]},suggestedPort:{name:'value',type:'file'}});
    }
    return response({path:'/arc',children:[]});
  });
  try{
    const controller=createSourceManager({document:runtime.doc,basePath:'/workspace',getState:()=>state,onBind:(...args)=>bindings.push(args),onPreview(){}});
    controller.open(state.graph.tasks[0]);await runtime.settle();runtime.doc.querySelector('[data-tab="url"]').click();
    const url=runtime.doc.querySelectorAll('input').find(node=>node.type==='url');
    const button=text=>runtime.doc.querySelectorAll('button').find(node=>node.textContent===text);
    const settle=async()=>{for(let i=0;i<4;i++)await runtime.settle();};
    url.value='https://data.example/first.fits';url.dispatch('input');
    button('Inspect URL').click();await settle();
    assert.equal(button('Use for runs').disabled,false);
    url.value='https://data.example/selected.fits';url.dispatch('input');
    assert.equal(button('Use for runs').disabled,true,'an edit must disarm the old inspected snapshot');
    assert.equal(addresses.length,1,'typing never fetches a URL');
    url.dispatch('keydown',{key:'Enter'});await settle();
    assert.equal(url.readOnly,true);
    assert.equal(button('Use for runs').disabled,true);
    finish();await settle();
    assert.equal(url.readOnly,false);
    button('Use for runs').click();
    assert.deepEqual(addresses,['https://data.example/first.fits','https://data.example/selected.fits']);
    assert.deepEqual(bindings.map(row=>[row[1],row[2]]),[[{sourceId:secondId,label:'Selected file'},'run']]);
  }finally{runtime.restore();}
});
