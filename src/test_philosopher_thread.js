const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict'),{webcrypto}=require('node:crypto');
const source=fs.readFileSync(process.argv[2] || require('node:path').join(__dirname,'static','philosopher_journals.js'),'utf8');
class El{
  constructor(){this.dataset={};this.value='';this.hidden=false;this.disabled=false;this.textContent='';this.children=[];this.handlers={};this.style={};this.classList={add(){},toggle(){},remove(){}};this.scrollHeight=500;this.scrollTop=100;}
  addEventListener(n,f){(this.handlers[n]||=[]).push(f);} async fire(n){for(const f of this.handlers[n]||[])await f({preventDefault(){},type:n,target:this,currentTarget:this});}
  replaceChildren(...a){this.children=a;} append(...a){this.children.push(...a);} setAttribute(){} showModal(){this.open=true;} close(){this.open=false;} scrollIntoView(){} querySelector(){return new El();} querySelectorAll(){return [];}
}
(async()=>{
 const els=new Map(),$=id=>{if(!els.has(id))els.set(id,new El());return els.get(id);};
 $('philosopher-ui').dataset={write:'true',name:'John Mills'};
 const api='/api/philosopher-journals',book={id:'book',title:'John and Confucius',mode:'guided',philosopher_name:'Confucius',philosopher_id:'confucius',portrait_ready:true};
 const turn=(role,content,sequence,mode='guided',qid=null)=>({role,content,sequence,mode,source:role==='user'?'user':qid?'curated':'generated',question_id:qid});
 let snapshot={session:{entry_id:'e2',mode:'guided',state:'sealed'},turns:[turn('guide','Question two',1,'guided','q2'),turn('user','Second old answer',2),turn('guide','Question three',3,'guided','q3')],questions_exhausted:false};
 let status='published',history=[{...turn('guide','Question one',1,'guided','q1'),entry_id:'e1'},{...turn('user','First old answer',2),entry_id:'e1'}],before={entry_id:'e1',sequence:1},balance=5,paid=0,posts=[],saved=[];
 const data=()=>({success:true,conversation:structuredClone(snapshot),entry_status:status,paid_requests:[],mode:snapshot.session.mode,history:{turns:structuredClone(history),before}});
 const reply=x=>({ok:true,headers:{get:()=> 'application/json'},json:async()=>({success:true,...x})});
 const win={confirm:()=>true};
 const fetch=async(url,opts)=>{
   const body=opts.body?Object.fromEntries(opts.body):null;if(body)posts.push({url,body});
   if(url===api+'/books')return reply({books:[book],paid_enabled:true});
   if(url===api+'/books/book/thread')return reply(data());
   if(url.startsWith(api+'/books/book/thread?')){before=null;return reply({history:{before:null,turns:[{...turn('guide','Oldest question',1,'guided','q0'),entry_id:'e0'}]}});}
   if(url===api+'/books/book/entries'){assert.equal(body.thread,'true');assert.equal(body.mode,'guided');history.push(...snapshot.turns.map(t=>({...t,entry_id:'e2'})));snapshot={session:{entry_id:'e3',mode:'guided',state:'open'},turns:[turn('guide','Question three',1,'guided','q3')],questions_exhausted:false};status='draft';return reply({conversation:snapshot});}
   if(url===api+'/credits')return reply({credits:{remaining_turns:balance}});
   if(url===api+'/entries/e3/mode'){assert.equal(Number(body.sequence),snapshot.turns.at(-1).sequence);snapshot.session.mode=body.mode;if(body.mode==='guided')snapshot.turns.push(turn('guide','Next free question',snapshot.turns.length+1,'guided','q4'));return reply(data());}
   if(url===api+'/entries/e3/reply'){assert.equal(body.confirmed,'true');paid++;balance--;snapshot.turns.push(turn('user',body.text,2,'conversational'),turn('guide','Paid reply',3,'conversational'));return reply({...data(),job:{id:'job',state:'completed'},credits:{remaining_turns:balance}});}
   if(url===api+'/entries/e3/answer'){assert.equal(body.sequence,'4');snapshot.turns.push(turn('user',body.text,5),turn('guide','Next question',6,'guided','q5'));return reply(data());}
   if(url===api+'/entries/e3/journal-preview')return reply({content:snapshot.turns.filter(t=>t.role==='user').map(t=>t.content).join('\n\n')});
   if(url==='/api/journals/entries/e3')return reply({entry:{title:'Reflection',ai_preference:'inherit'}});
   if(url===api+'/entries/e3/finish'){return reply({content:snapshot.turns.filter(t=>t.role==='user').map(t=>t.content).join('\n\n'),save_url:'/api/journals/entries/e3/save'});}
   if(url==='/api/journals/entries/e3/save'){saved.push(body.content);status='published';snapshot.session.state='sealed';return reply({entry:{status:'published'}});}
   throw Error('unexpected '+url);
 };
 vm.runInNewContext(source,{window:win,document:{getElementById:$,createElement:()=>new El(),querySelectorAll:()=>[],dispatchEvent(){}},Image:El,crypto:webcrypto,Uint8Array,URLSearchParams,fetch,Date,CustomEvent:class{}});
 assert.equal(win.LegacyPhilosopherJournals.openEntry,undefined);
 await win.LegacyPhilosopherJournals.loadBooks();await win.LegacyPhilosopherJournals.openThread(book);
 const contents=()=>$('philosopher-turns').children.filter(x=>x.className?.startsWith('philosopher-turn ')).map(x=>x.children[1].textContent);
 assert.deepEqual(contents(),['Question one','First old answer','Question two','Second old answer','Question three']);
 assert.equal(posts.length,0);assert.equal($('philosopher-guide-portrait').children[1].src,api+'/portraits/confucius');console.log('PASS: One chat reads all available saved checkpoints with original portrait and zero writes.');
 await $('philosopher-turns').children[0].fire('click');assert.equal(contents()[0],'Oldest question');console.log('PASS: Earlier history prepends in chronological order.');
 await $('philosopher-thread-continue').fire('click');
 assert.equal(contents().filter(t=>t==='Question three').length,1);assert.equal($('philosopher-session').open,true);
 console.log('PASS: Continuing a saved guided thread keeps history and shows carried question once.');
 await $('philosopher-mode-conversational').fire('click');assert.equal(paid,0);assert.equal($('philosopher-send').textContent,'Reply · 1 credit');
 $('philosopher-answer').value='New paid reflection';await $('philosopher-reply').fire('submit');assert.equal(paid,1);
 await $('philosopher-mode-guided').fire('click');assert.equal(paid,1);assert.equal($('philosopher-send').textContent,'Save & continue');
 $('philosopher-answer').value='New free reflection';await $('philosopher-reply').fire('submit');assert.equal(paid,1);
 assert(contents().includes('First old answer')&&contents().includes('New paid reflection')&&contents().includes('New free reflection'));
 console.log('PASS: Switching both ways preserves the thread; explicit paid reply is the only paid attempt.');
 await $('philosopher-finish').fire('click');assert.equal($('philosopher-human-text').textContent,'New paid reflection\n\nNew free reflection');
 await $('philosopher-review').fire('submit');assert.deepEqual(saved,['New paid reflection\n\nNew free reflection']);
 assert.equal($('philosopher-session').open,true);assert.equal($('philosopher-thread-continue-wrap').hidden,false);
 assert(contents().includes('First old answer')&&contents().includes('New free reflection'));
 console.log('PASS: Save publishes only new human answers and does not close or erase the chat.');
})().catch(e=>{console.error(e);process.exitCode=1;});
