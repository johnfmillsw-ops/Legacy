const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),{webcrypto}=require('node:crypto');
const source=fs.readFileSync(process.argv[2] || require('node:path').join(__dirname,'static','philosopher_journals.js'),'utf8');
class Element {
  constructor(){this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.readOnly=false;this.textContent='';this.handlers={};this.children=[];this.style={};this.classList={add(){},remove(){},toggle(){}};}
  addEventListener(n,f){(this.handlers[n]||=[]).push(f);}
  async fire(n){for(const f of this.handlers[n]||[])await f({preventDefault(){},type:n,target:this,currentTarget:this});}
  replaceChildren(...a){this.children=a;}
  append(...a){this.children.push(...a);}
  setAttribute(){} scrollIntoView(){} showModal(){this.open=true;} close(){this.open=false;} querySelector(){return new Element();} querySelectorAll(){return [];}
}
const api='/api/philosopher-journals', original='/api/journals/entries/e';
async function make({mode='guided',existing=false,exhausted=false}={}){
  const map=new Map();
  const $=id=>{if(!map.has(id))map.set(id,new Element());return map.get(id);};
  $('philosopher-ui').dataset={write:'true',name:'Example'};
  const turn=(role,content,sequence)=>({role,content,sequence});
  let turns=[turn('guide','Question one',1)];
  if(existing)turns.push(turn('user','Prior answer',2),turn('guide','Next question',3));
  const calls=[],tokens=new Map();
  const state={fail:null};
  const snap=()=>({success:true,conversation:{session:{entry_id:'e',mode,state:'open'},turns:turns.map(t=>({...t})),questions_exhausted:exhausted&&turns.at(-1).role==='user'},entry_status:'draft',paid_requests:[]});
  const win={confirm(){throw Error('Unexpected paid confirmation');}};
  const response=data=>({ok:true,headers:{get:()=> 'application/json'},json:async()=>data});
  async function fetch(url,opts){
    const body=opts.body?Object.fromEntries(opts.body):null;calls.push({url,body});
    if(url===api+'/entries/e/answer'){
      if(state.fail==='before'){state.fail=null;throw Error('Network unavailable');}
      if(!tokens.has(body.request_token)){
        assert.equal(Number(body.sequence),turns.at(-1).sequence);
        turns.push(turn('user',body.text,turns.at(-1).sequence+1));
        if(!exhausted)turns.push(turn('guide','Next question',turns.at(-1).sequence+1));
        tokens.set(body.request_token,body.text);
      }
      if(state.fail==='after'){state.fail=null;throw Error('Response lost');}
      return response(snap());
    }
    if(url===api+'/books')return response({success:true,books:[],paid_enabled:true});
    if(url===api+'/books/b/thread')return response({...snap(),mode,history:{turns:[],before:null}});
    if(url===api+'/entries/e')return response(snap());
    if(url===api+'/entries/e/journal-preview')return response({success:true,content:turns.filter(t=>t.role==='user').map(t=>t.content).join('\n')});
    if(url===original)return response({success:true,entry:{title:'Reflection',ai_preference:'private'}});
    if(url===api+'/credits')return response({success:true,credits:{remaining_turns:1}});
    throw Error('Unexpected request: '+url);
  }
  vm.runInNewContext(source,{window:win,document:{getElementById:$,createElement:()=>new Element(),querySelectorAll:()=>[],dispatchEvent(){}},crypto:webcrypto,Uint8Array,URLSearchParams,fetch,Date,CustomEvent:class{}});
  await win.LegacyPhilosopherJournals.loadBooks();
  await win.LegacyPhilosopherJournals.openThread({id:'b',title:'Example and Musashi',mode,philosopher_name:'Musashi',philosopher_id:'musashi',portrait_ready:false});
  const input=$('philosopher-answer'),finish=$('philosopher-finish'),review=$('philosopher-review');
  return {$,input,finish,review,calls,state,answers:()=>calls.filter(c=>c.url.endsWith('/answer')),type:async t=>{input.value=t;await input.fire('input');},click:()=>finish.fire('click'),next:()=>$('philosopher-reply').fire('submit')};
}
(async()=>{
  let x=await make();
  assert.equal(x.finish.disabled,true);await x.type('First reflection');assert.equal(x.finish.disabled,false);await x.click();
  assert.equal(x.answers().length,1);assert.equal(x.review.hidden,false);assert.equal(x.$('philosopher-human-text').textContent,'First reflection');assert.equal(x.$('philosopher-entry-privacy').value,'private');assert.equal(x.input.value,'');
  console.log('PASS: First typed answer saves and opens existing human-only review without publishing.');
  x=await make();await x.type('One');await x.next();await x.type('Two');await x.click();assert.equal(x.answers().length,2);assert.equal(x.$('philosopher-human-text').textContent,'One\nTwo');
  console.log('PASS: Continue and finish share the same answer path.');
  x=await make({existing:true});await x.click();assert.equal(x.answers().length,0);assert.equal(x.review.hidden,false);
  console.log('PASS: Previously saved entry opens review without another answer.');
  x=await make();await x.type('Retry safely');x.state.fail='before';await x.click();assert.equal(x.review.hidden,true);assert.equal(x.input.value,'Retry safely');await x.click();assert.equal(x.answers().length,2);assert.equal(x.answers()[0].body.request_token,x.answers()[1].body.request_token);assert.equal(x.review.hidden,false);
  console.log('PASS: Failed save retains draft and retries with the same token.');
  x=await make();await x.type('Already saved');x.state.fail='after';await x.click();assert.equal(x.review.hidden,true);await x.$('philosopher-refresh').fire('click');assert.equal(x.input.value,'');await x.click();assert.equal(x.answers().length,1);assert.equal(x.$('philosopher-human-text').textContent,'Already saved');
  console.log('PASS: Lost response reconciled on refresh without duplicating answer.');
  x=await make({exhausted:true});await x.type('Final answer');await x.click();assert.equal(x.review.hidden,false);assert.equal(x.answers().length,1);
  console.log('PASS: Final question can finish an exhausted bank.');
  x=await make({mode:'conversational',existing:true});await x.type('Unsent paid reply');await x.click();assert.equal(x.review.hidden,true);assert.equal(x.answers().length,0);assert.equal(x.calls.filter(c=>c.url.endsWith('/reply')).length,0);
  console.log('PASS: Finish cannot dispatch or charge an unsent paid reply.');
})().catch(e=>{console.error(e);process.exitCode=1;});
