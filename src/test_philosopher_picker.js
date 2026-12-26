const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),{webcrypto}=require('node:crypto');
const source=fs.readFileSync(process.argv[2] || require('node:path').join(__dirname,'static','philosopher_journals.js'),'utf8');
class El {
  constructor(){this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.checked=false;this.textContent='';this.handlers={};this.children=[];this.style={};this.classList={add(){},remove(){},toggle(){}};this.queries=new Map();}
  addEventListener(n,f){(this.handlers[n]||=[]).push(f);}
  async fire(n){for(const f of this.handlers[n]||[])await f({preventDefault(){},type:n,target:this,currentTarget:this});}
  replaceChildren(...a){this.children=a;}
  append(...a){this.children.push(...a);}
  setAttribute(){} showModal(){this.open=true;} close(){this.open=false;} reset(){}
  querySelector(s){if(!this.queries.has(s))this.queries.set(s,new El());return this.queries.get(s);}
  querySelectorAll(s){return s==='.philosopher-choice'?this.children.filter(x=>x.className==='philosopher-choice'):[];}
}
(async()=>{
  const els=new Map(),$=id=>{if(!els.has(id))els.set(id,new El());return els.get(id);};
  $('philosopher-ui').dataset={write:'true',name:'John Mills'};
  const form=$('philosopher-create'),guided=form.querySelector('[value="guided"]');
  guided.checked=true;guided.value='guided';
  form.queries.set('input[name="philosopher-mode"]:checked',guided);
  const calls=[];
  const musashi={id:'miyamoto-musashi',display_name:'Miyamoto Musashi',guided_ready:true,portrait_ready:true,conversational_ready:true};
  let plato={id:'wd-q859',display_name:'Plato',guided_ready:false,portrait_ready:false,conversational_ready:true};
  const reply=data=>({ok:true,headers:{get:()=> 'application/json'},json:async()=>({success:true,...data})});
  const win={confirm:()=>true};
  vm.runInNewContext(source,{window:win,document:{getElementById:$,createElement:()=>new El(),querySelectorAll:()=>[],dispatchEvent(){}},Image:El,crypto:webcrypto,Uint8Array,URLSearchParams,fetch:async(url,opts)=>{
    const body=opts.body?Object.fromEntries(opts.body):null;calls.push({url,body});
    if(url.endsWith('/catalog?language=en'))return reply({figures:[musashi],paid_enabled:false});
    if(url.endsWith('/resolve'))return reply(body.name==='Palto'?{figure:null,suggestions:['Plato']}:{figure:plato,suggestions:[]});
    if(url.endsWith('/prepare')){assert.equal(body.philosopher_id,plato.id);plato={...plato,[body.kind==='questions'?'guided_ready':'portrait_ready']:true};return reply({status:'available',figure:plato});}
    if(url.endsWith('/books'))return reply({book:{id:'new-book',title:body.title,philosopher_id:body.philosopher_id}});
    throw Error(url);
  },Date,CustomEvent:class{}});
  const grid=$('philosopher-catalog'),submit=$('philosopher-create-submit'),search=$('philosopher-search'),title=$('philosopher-title');
  await win.LegacyPhilosopherJournals.showPicker();
  assert.equal(submit.disabled,true);
  await form.fire('submit');assert.equal(calls.length,1);
  console.log('PASS: Opening picker cannot silently create Musashi.');
  await grid.children.find(x=>x.className==='philosopher-choice').fire('click');
  assert.equal(submit.disabled,false);
  search.value='Palto';await search.fire('input');assert.equal(submit.disabled,true);
  await $('philosopher-find').fire('click');assert.equal(submit.disabled,true);
  assert.equal(calls.filter(c=>c.url.endsWith('/prepare')).length,0);
  console.log('PASS: Replacing search clears old selection; typo lookup never prepares assets.');
  await grid.children.find(x=>x.textContent==='Plato').fire('click');
  assert.equal(submit.disabled,true);
  await grid.children.find(x=>x.className==='philosopher-choice').fire('click');
  assert.equal(title.value,'John and Plato');assert.equal(submit.disabled,true);
  await $('philosopher-prepare').fire('click');
  assert.equal(submit.disabled,false);
  assert.equal(calls.filter(c=>c.url.endsWith('/prepare')).length,2);
  title.value='My own title';await form.fire('submit');
  const created=calls.find(c=>c.url.endsWith('/books'));
  assert.equal(created.body.philosopher_id,'wd-q859');assert.equal(created.body.title,'My own title');
  console.log('PASS: Explicit verified Plato selection, one request per missing asset, editable title independent of philosopher.');
})().catch(e=>{console.error(e);process.exitCode=1;});
