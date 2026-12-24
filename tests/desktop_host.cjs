// Offline host emulator. The only actual executable launched here is the local ledger.
"use strict";
const {strict:assert} = require("node:assert");
const {spawnSync} = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const [root,home] = process.argv.slice(2);
const drive = vm.runInThisContext(fs.readFileSync(path.join(root,"hunchhive/desktop.js"),"utf8"));
const jobs = [{role:"captain"}, {role:"coordinator",model:"gpt-6.3-astra",effort:"ultra"}];
const hh = path.join(root,"hh");
const active = new Map();
let serial = 0, relayed = 0;
const project = "P001";
const check = (...args) => {
  const r=spawnSync(hh,["--home",home,...args],{encoding:"utf8"});
  assert.equal(r.status,0,r.stderr);
  return JSON.parse(r.stdout);
};
const data = () => check("show",project);
const answer = (text,summary) => {
  const ticket = text.match(/[a-f0-9]{32}/)[0];
  return {completed:JSON.stringify({ticket,tools_used:[],answer:{summary,next:"trial"}})};
};
const tools = {
  list_agent_models:async()=>"- " + String.fromCharCode(96) + "gpt-6.3-astra" + String.fromCharCode(96) +
      ": Reasoning efforts: low, high, medium, xhigh, max, ultra, persistent.",
  exec_command:async({cmd})=>{
    assert(!cmd.includes("--backend cli"));
    const r=spawnSync("/bin/sh",["-c",cmd],{encoding:"utf8"});
    return {output:r.stdout+r.stderr,exit_code:r.status};
  },
  multi_agent_v1__spawn_agent:async args=>{
    assert.equal(args.fork_context,false);
    assert.equal(args.agent_type,"default");
    if (args.model) assert.equal(args.reasoning_effort,"ultra");
    const agent_id="agent-"+(++serial);
    active.set(agent_id,answer(args.message,"initial"));
    return {agent_id,nickname:"Test"};
  },
  multi_agent_v1__send_input:async({target,message,interrupt})=>{
    assert.equal(interrupt,false);
    assert(active.has(target));
    assert(message.includes("shared note"));
    active.set(target,answer(message,"updated"));
    return {submission_id:"sid-"+(++relayed)};
  },
  multi_agent_v1__wait_agent:async({targets:[id]})=>({timed_out:false,status:{[id]:active.get(id)}}),
  multi_agent_v1__close_agent:async({target})=>{
    const previous_status=active.get(target);
    active.delete(target);
    return {previous_status};
  }
};
function run(overrides={}) {
  return drive({tools,hh,home,project,jobs,approvedModels:["gpt-6.3-astra"],...overrides});
}
(async()=>{
  await assert.rejects(run({tools:{}}));
  await assert.rejects(run({approvedModels:[]}));
  await assert.rejects(run({jobs:{role:"captain",tools:"web",focus:"public"}}));
  await assert.rejects(run({jobs:{role:"coordinator",require_identity:true}}));
  await assert.rejects(run({jobs:{role:"coordinator",model:"unlisted"},approvedModels:["unlisted"]}));
  assert.equal(data().usage.calls,0);
  const results=await run();
  assert.deepEqual(results.map(r=>r.status),["complete","complete"]);
  assert.equal(data().usage.active,0);
  assert.equal(active.size,0);
  const note=check("post",project,"shared note");
  const unsafe = "'$HOME$(touch SHOULD_NOT_EXIST)\nHH_NATIVE_JSON\nexit 99";
  const [chat]=await run({jobs:{role:"captain",focus:unsafe,follow_up:note.id}});
  assert.equal(chat.summary,"updated");
  assert(!fs.existsSync("SHOULD_NOT_EXIST"));
  assert.equal(data().usage.calls,4);
  assert.equal(active.size,0);
  const [mismatch]=await run({jobs:jobs[0],tools:{...tools,multi_agent_v1__wait_agent:async({targets:[id]})=>
      ({timed_out:false,status:{[id]:{completed:"different"}}})}});
  assert.equal(mismatch.status,"failed");
  const [refused]=await run({jobs:jobs[0],tools:{...tools,multi_agent_v1__spawn_agent:async()=>{
    throw Error("agent_thread_limit_reached");
  }}});
  assert.equal(refused.status,"failed");
  assert.equal(data().usage.active,0);
  let cycle=0;
  const members = {...tools,multi_agent_v1__spawn_agent:async args=>{
    const handle=await tools.multi_agent_v1__spawn_agent(args);
    const input=JSON.parse(args.message.split("\n\n").pop());
    assert.equal(input.commission,"Restricted commission wording");
    assert.equal(input.requested_model,args.model);
    const ticket=JSON.parse(active.get(handle.agent_id).completed).ticket;
    cycle++;
    handle.nickname="Member "+cycle;
    if(cycle>1) assert(args.message.includes("Member 1@gpt-6.3-astra"));
    const posts=cycle===1 ? [{title:"An observation",body:"New observation"}] :
      cycle===2 ? [{reply:input.forum.find(m=>m.body==="New observation").id,body:"Recheck"}] : [];
    active.set(handle.agent_id,{completed:JSON.stringify({ticket,tools_used:[],
      answer:{posts,summary:"research",next:"recheck"}})});
    return handle;
  }};
  const waves=await run({tools:members,jobs:{model:"gpt-6.3-astra",effort:"ultra"},rounds:4});
  assert.equal(cycle,3); // no new posts after the third round
  assert.deepEqual(waves.map(x=>x.round),[1,2,3]);
  assert(waves.every(x=>x.status==="complete"));
  assert.equal(waves[1].posts[0].thread,waves[0].posts[0].id);
  assert.equal(waves[1].alias,"Member 2@gpt-6.3-astra");
  assert.equal(active.size,0);
  const [lost]=await run({jobs:jobs[0],tools:{...tools,multi_agent_v1__close_agent:async()=>{
    throw Error("unknown closure");
  }}});
  assert.equal(lost.status,"pending");
  assert.deepEqual(check("recover",project).pending,[lost.id]);
  assert.equal(data().usage.calls,10);
  assert.equal(check("verify").integrity,"ok");
  console.log("native checks passed");
})().catch(e=>{console.error(e);process.exitCode=1;});
