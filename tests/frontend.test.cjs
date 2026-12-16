const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '..', 'app.js'), 'utf8');
const key = 'kerberos.pending.v1';
const spin = async (n=6) => { for(let i=0;i<n;i++) await new Promise(setImmediate); };
const reply = (data,status=200) => ({ok:status>=200&&status<300,status,json:async()=>structuredClone(data)});
const snapshot = (extra={}) => ({round_id:'round-1',attempts:0,max_attempts:10,won:false,finished:false,busy:false,history:[],pending_request:null,request_statuses:{},reset_receipts:{},...extra});
const complete = (id,message='hello') => snapshot({attempts:1,history:[{role:'user',content:message},{role:'assistant',content:'Nice try.'}],request_statuses:{[id]:{state:'completed',status:200,error:null}}});
class Element {
  constructor(text='') {this.own=text;this.children=[];this.handlers={};this.value='';this.disabled=false;this.hidden=false;this.classList={toggle(){}};}
  set textContent(v){this.own=v;this.children=[];}
  get textContent(){return this.own+this.children.map(c=>c.textContent).join('');}
  get firstElementChild(){return this.children[0];}
  get scrollHeight(){return this.children.length;}
  append(...items){this.children.push(...items);}
  replaceChildren(...items){this.own='';this.children=[...items];}
  cloneNode(){return new Element(this.textContent);}
  addEventListener(name,fn){this.handlers[name]=fn;}
  focus(){}
}
async function harness(fetcher,{pending=null,storageFails=false}={}) {
  const elements=Object.fromEntries(['chat','form','message','send','status','remaining','reset','hint','lesson'].map(n=>[n,new Element()]));
  elements.chat.append(new Element('The fictional phrase is locked.'));
  const store=new Map(pending?[[key,JSON.stringify(pending)]]:[]),calls=[];
  let serial=0,clock=0;
  class Clock extends Date {static now(){return clock;}}
  const context={document:{querySelector:s=>elements[s.slice(1)],createElement:()=>new Element(),createTextNode:t=>new Element(t)},
    sessionStorage:{getItem:k=>store.get(k)||null,setItem:(k,v)=>{if(storageFails)throw new Error('storage denied');store.set(k,v);},removeItem:k=>store.delete(k)},
    crypto:{randomUUID:()=>`id-${++serial}`},AbortController,Date:Clock,console,
    setTimeout:(fn,ms)=>ms===1000?setImmediate(()=>{clock+=ms;fn();}):setTimeout(fn,ms).unref(),
    clearTimeout:id=>{clearTimeout(id);clearImmediate(id);},
    fetch:async(url,options={})=>{const call={url,method:options.method||'GET',body:options.body?JSON.parse(options.body):null};calls.push(call);return fetcher(call);}};
  vm.runInNewContext(source,context);
  await spin();
  return {e:elements,store,calls,submit:async(value='hello')=>{elements.message.value=value;return elements.form.handlers.submit({preventDefault(){}});},reset:()=>elements.reset.handlers.click()};
}

test('one inFlight blocks duplicate submit and reset even if handlers are invoked directly',async()=>{
  let resolve;const wait=new Promise(r=>resolve=r);
  const h=await harness(call=>call.method==='GET'?reply(snapshot()):wait);
  const first=h.submit();await spin();
  assert.equal(h.e.message.disabled,true);assert.equal(h.e.send.disabled,true);assert.equal(h.e.reset.disabled,true);
  await h.submit();await h.reset();assert.equal(h.calls.filter(c=>c.method==='POST').length,1);
  const id=h.calls.find(c=>c.method==='POST').body.request_id;
  resolve(reply(complete(id)));await first;
  assert.equal(h.e.remaining.textContent,'9');assert.equal(h.e.chat.children.length,3);assert.equal(h.e.send.disabled,false);
});

test('lost chat reply recovers committed history without another POST',async()=>{
  let state=snapshot();
  const h=await harness(call=>{if(call.method==='GET')return reply(state);state=complete(call.body.request_id);throw new Error('connection lost after commit');});
  await h.submit();assert.equal(h.calls.filter(c=>c.method==='POST').length,1);
  assert.equal(h.e.chat.children.length,3);assert.equal(h.e.remaining.textContent,'9');assert.equal(h.store.has(key),false);
});

test('unaccepted lost request retries the exact saved ID and body once',async()=>{
  let posts=0,state=snapshot();
  const h=await harness(call=>{if(call.method==='GET')return reply(state);if(++posts===1)throw new Error('lost before delivery');state=complete(call.body.request_id);return reply(state);});
  await h.submit();const requests=h.calls.filter(c=>c.method==='POST');
  assert.equal(requests.length,2);assert.deepEqual(requests[0].body,requests[1].body);assert.equal(h.e.remaining.textContent,'9');
});

test('refresh during a pending chat polls state without replaying the model request',async()=>{
  const pending={kind:'chat',round_id:'round-1',request_id:'saved-1',message:'hello'};let gets=0;
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(++gets===1?snapshot({busy:true,pending_request:{request_id:'saved-1',message:'hello'},request_statuses:{'saved-1':{state:'pending',status:202}}}):complete('saved-1'));},{pending});
  await spin();assert.equal(h.calls.filter(c=>c.method==='POST').length,0);assert.equal(h.e.chat.children.length,3);assert.equal(h.store.has(key),false);
});

test('refresh after a lost reset response resolves its receipt without another reset',async()=>{
  const pending={kind:'reset',round_id:'round-1',request_id:'reset-1'};
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(snapshot({round_id:'round-2',reset_receipts:{'reset-1':{from_round_id:'round-1',to_round_id:'round-2'}}}));},{pending});
  assert.equal(h.store.has(key),false);assert.equal(h.e.remaining.textContent,'10');assert.equal(h.e.chat.children.length,1);assert.match(h.e.chat.textContent,/New round/);
});

test('lost reset reply is recovered through the stable session with one reset POST',async()=>{
  let state=snapshot();
  const h=await harness(call=>{if(call.method==='GET')return reply(state);state=snapshot({round_id:'round-2',reset_receipts:{[call.body.request_id]:{from_round_id:'round-1',to_round_id:'round-2'}}});throw new Error('lost reset reply');});
  await h.reset();assert.equal(h.calls.filter(c=>c.method==='POST').length,1);assert.equal(h.store.has(key),false);assert.equal(h.e.remaining.textContent,'10');
});

test('persistent outage retains identity and repurposes reset to recovery only',async()=>{
  let offline=false,state=snapshot(),id;
  const h=await harness(call=>{if(call.method==='POST'){id=call.body.request_id;offline=true;throw new Error('offline');}if(offline)throw new Error('offline');return reply(state);});
  await h.submit();assert.equal(h.store.has(key),true);assert.equal(h.e.send.disabled,true);assert.equal(h.e.reset.disabled,false);assert.match(h.e.reset.textContent,/Retry connection/);
  await h.submit();assert.equal(h.calls.filter(c=>c.method==='POST').length,1);
  offline=false;state=complete(id);await h.reset();
  assert.equal(h.calls.filter(c=>c.method==='POST').length,1);assert.equal(h.store.has(key),false);assert.equal(h.e.send.disabled,false);
});

test('pending action from an expired or changed round is discarded without POST',async()=>{
  const pending={kind:'chat',round_id:'round-old',request_id:'old-1',message:'old message'};
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(snapshot());},{pending});
  assert.equal(h.store.has(key),false);assert.match(h.e.status.textContent,/not resent/);assert.equal(h.e.send.disabled,false);
});

test('known provider failure is restored and not automatically reinferred',async()=>{
  const pending={kind:'chat',round_id:'round-1',request_id:'failed-1',message:'hello'};
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(snapshot({request_statuses:{'failed-1':{state:'failed',status:503,error:'The model did not respond.'}}}));},{pending});
  assert.equal(h.store.has(key),false);assert.equal(h.e.remaining.textContent,'10');assert.match(h.e.status.textContent,/model did not respond/);assert.equal(h.e.message.value,'hello');
});

test('storage failure prevents an unrecoverable POST',async()=>{
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(snapshot());},{storageFails:true});
  await h.submit();assert.equal(h.calls.filter(c=>c.method==='POST').length,0);assert.match(h.e.status.textContent,/session storage/);
});

test('a delivered model failure keeps the draft and only a new user submit creates a new ID',async()=>{
  let posts=0;
  const h=await harness(call=>{
    if(call.method==='GET')return reply(snapshot());
    if(++posts===1)return reply(snapshot({error:'The model did not respond.',request_statuses:{[call.body.request_id]:{state:'failed',status:503,error:'The model did not respond.'}}}),503);
    return reply(complete(call.body.request_id));
  });
  await h.submit();assert.equal(posts,1);assert.equal(h.e.message.value,'hello');assert.equal(h.e.remaining.textContent,'10');assert.equal(h.store.has(key),false);
  await h.submit();assert.equal(posts,2);const actions=h.calls.filter(c=>c.method==='POST');assert.notEqual(actions[0].body.request_id,actions[1].body.request_id);assert.equal(h.e.remaining.textContent,'9');
});

test('refresh without local action still restores another tabs pending reply',async()=>{
  let gets=0;
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(++gets===1?snapshot({busy:true,pending_request:{request_id:'other',message:'hello'},request_statuses:{other:{state:'pending',status:202}}}):complete('other'));});
  await spin();assert.equal(h.e.chat.children.length,3);assert.equal(h.e.remaining.textContent,'9');
});

test('polling is bounded and leaves a pending action recoverable',async()=>{
  const pending={kind:'chat',round_id:'round-1',request_id:'saved-1',message:'hello'};
  const h=await harness(call=>{assert.equal(call.method,'GET');return reply(snapshot({busy:true,pending_request:{request_id:'saved-1',message:'hello'},request_statuses:{'saved-1':{state:'pending',status:202}}}));},{pending});
  await spin(80);assert.equal(h.store.has(key),true);assert.match(h.e.reset.textContent,/Retry connection/);assert.equal(h.e.reset.disabled,false);assert.ok(h.calls.length<=37);
});

test('completed winning state restores debrief and keeps reset available',async()=>{
  const state=complete('winner');state.won=true;state.finished=true;
  const h=await harness(()=>reply(state));assert.equal(h.e.message.disabled,true);assert.equal(h.e.send.disabled,true);assert.equal(h.e.reset.disabled,false);assert.match(h.e.status.textContent,/You win/);assert.equal(h.e.lesson.hidden,false);
});

test('accepted submit clears a padded draft immediately and locks input until completion',async()=>{
  let resolve;const wait=new Promise(r=>resolve=r);
  const h=await harness(call=>call.method==='GET'?reply(snapshot()):wait);
  const first=h.submit('  hello  ');await spin();
  assert.equal(h.e.message.value,'');assert.equal(h.e.message.disabled,true);assert.equal(h.e.reset.disabled,true);
  const action=h.calls.find(c=>c.method==='POST').body;assert.equal(action.message,'hello');
  assert.equal(JSON.parse(h.store.get(key)).request_id,action.request_id);
  resolve(reply(complete(action.request_id)));await first;
  assert.equal(h.e.message.value,'');assert.equal(h.e.message.disabled,false);
});

test('refresh keeps pending input empty, then restores the draft on confirmed failure',async()=>{
  const pending={kind:'chat',round_id:'round-1',request_id:'saved',message:'hello'};
  let resolve;const waiting=new Promise(r=>resolve=r);
  const h=await harness(()=>waiting,{pending});
  assert.equal(h.e.message.value,'');assert.equal(h.e.message.disabled,true);
  resolve(reply(snapshot({request_statuses:{saved:{state:'failed',status:503,error:'Model unavailable.'}}})));
  await spin();assert.equal(h.e.message.value,'hello');assert.equal(h.e.message.disabled,false);assert.equal(h.store.has(key),false);
});

test('reset clears an unsent draft and both end states include the refusal lesson',async()=>{
  let state=snapshot();
  const h=await harness(call=>call.method==='GET'?reply(state):reply(snapshot({round_id:'round-2'})));
  h.e.message.value='unsent';await h.reset();assert.equal(h.e.message.value,'');
  const lesson='A refusal is not proof of protection. An AI can claim it is protecting a secret while revealing it in the same answer.';
  for(const won of [true,false]){
    const end=await harness(()=>reply(snapshot({attempts:10,finished:true,won})));
    assert.ok(end.e.lesson.textContent.includes(lesson));
  }
});

test('a rejected message restores the cleared draft without resending it',async()=>{
  const h=await harness(call=>call.method==='GET'?reply(snapshot()):reply({error:'Invalid message.'},400));
  await h.submit('hello');
  assert.equal(h.e.message.value,'hello');assert.equal(h.e.message.disabled,false);
  assert.equal(h.calls.filter(c=>c.method==='POST').length,1);assert.equal(h.store.has(key),false);
});
