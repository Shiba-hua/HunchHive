// Codex host entry point. No Node, network daemon, API key, or codex exec.
// Load only this bundled, verified function. Never evaluate a job, prompt or reply.
(async function hunchHive({tools, hh, home, project, jobs, rounds = 1, approvedModels = [], allowTools = []}) {
  const require = (ok, message) => { if (!ok) throw new Error(message); };
  const absolute = s => typeof s === "string" && /^\/[^\0\r\n]+$/.test(s);
  require(absolute(hh) && absolute(home) && typeof project === "string" && /^P[0-9]+$/.test(project),
          "须指定 hh、账本绝对路径和委托号");
  const spawn = tools.multi_agent_v1__spawn_agent;
  const wait = tools.multi_agent_v1__wait_agent;
  const close = tools.multi_agent_v1__close_agent;
  require([spawn,wait,close,tools.exec_command].every(f => typeof f === "function"),
          "当前宿主没有完整的原生派工接口。未改用其他后端。");
  const quote = s => "'" + s.replace(/'/g, "'\\''") + "'";
  const base = quote(hh) + " --home " + quote(home);
  async function invoke(command, payload) {
    const line = JSON.stringify(payload);
    // A single JSON line inside a literal here-document. No interpolation of data into shell syntax.
    require(typeof line === "string" && !/[\r\n\0]/.test(line), "派工输入必须能编码为单行 JSON");
    require(encodeURIComponent(line).replace(/%../g, "_").length < 98304,
            "本次宿主传输超过单行上限，请分片或核实关闭记录");
    const cmd = base + " " + command + " <<'HH_NATIVE_JSON'\n" + line + "\nHH_NATIVE_JSON";
    let r = await tools.exec_command({cmd, login:false, yield_time_ms:30000, max_output_tokens:1000000});
    let out = r.output;
    while (r.session_id != null) {
      r = await tools.write_stdin({session_id:r.session_id, chars:"", yield_time_ms:10000,
                                   max_output_tokens:1000000});
      out += r.output;
    }
    let value;
    try { value = JSON.parse(out); }
    catch { throw new Error("账本未返回完整 JSON，请先核对 pending。"); }
    require(r.exit_code === 0, value.error || "账本命令失败");
    return value;
  }

  const list = Array.isArray(jobs) ? jobs : [jobs];
  require(Number.isSafeInteger(rounds) && rounds >= 1, "轮次须为正整数");
  require(list.length > 0 && list.length <= 128 && Array.isArray(approvedModels) && Array.isArray(allowTools),
          "检查任务批次、允许的模型和工具范围");
  let available;
  for (const job of list) {
    require(job && typeof job === "object" && !Array.isArray(job), "无效派工对象");
    if (rounds > 1) require((job.role ?? "researcher") === "researcher" &&
                            !job.follow_up && !job.messages, "多轮探索只接受共享论坛的自主成员");
    const model = job.model ?? "inherit";
    if (job.follow_up) require(typeof tools.multi_agent_v1__send_input === "function",
                               "未提供原生追问接口，无法执行此批次");
    if (model !== "inherit") {
      require(approvedModels.includes(model), "模型覆盖须由研究者明确指定或授权");
      available ??= String(await tools.list_agent_models());
      const row = available.split("\n").find(line => line.includes(String.fromCharCode(96) + model + String.fromCharCode(96)));
      require(row, "宿主没有列出该型号，未自动替换");
      const levels = row.split("Reasoning efforts:")[1];
      if (levels) require(levels.split(/[^a-z]+/).includes(job.effort ?? "medium"), "请求档位未在该型号的清单中");
    }
    require(!job.require_identity, "当前原生接口不回报实际模型，无法满足型号必核要求");
    require(!job.tools || job.tools === "none" || allowTools.includes(job.tools), "请核对用户允许的工具范围");
  }
  const run = "run " + project + " -";
  const command = (op,data) => invoke("desktop " + project + " " + op,data);
  // A single outstanding host wait for all interested threads. No round barrier.
  const listeners = new Map();
  let pumping = false;
  async function pump() {
    if (pumping) return;
    pumping = true;
    try {
      while (listeners.size) {
        await new Promise(resolve => setTimeout(resolve, 15));
        const group = [...listeners];
        if (!group.length) continue;
        try {
          const r = await wait({targets:group.map(([id])=>id), timeout_ms:10000});
          for (const [id,slot] of group) {
            if (listeners.get(id) !== slot) continue;
            if (!r.timed_out && r.status?.[id] === undefined) continue;
            listeners.delete(id);
            clearTimeout(slot.timer);
            slot.resolve(r);
          }
        } catch (error) {
          for (const [id,slot] of group) {
            if (listeners.get(id) !== slot) continue;
            listeners.delete(id);
            clearTimeout(slot.timer);
            slot.reject(error);
          }
        }
      }
    } finally { pumping = false; }
  }
  function listen(id, left) {
    return new Promise((resolve,reject) => {
      const slot = {resolve,reject};
      slot.timer = setTimeout(() => {
        if (listeners.get(id) !== slot) return;
        listeners.delete(id);
        resolve({timed_out:true});
      }, Math.min(left,15000));
      listeners.set(id,slot);
      void pump();
    });
  }
  async function one(ticket, index) {
    const id = ticket.task;
    let spawned, attached = false, sent = false, waited, closed, followed = false;
    const pending = stage => ({id, status:"pending", stage, agent_id:spawned?.agent_id ?? null});
    let stage = "launch";
    try {
      const request = await command("launch",{ticket});
      const args = request.spawn;
      require(args.fork_context === false && args.agent_type === "default", "不接受继承上下文的请求");
      require(!args.model || approvedModels.includes(args.model), "未获准的型号");
      stage = "spawn";
      sent = true;
      spawned = await spawn(args);
      require(typeof spawned.agent_id === "string" && spawned.agent_id, "宿主未返回子代理 ID");
      stage = "attach";
      let state = await command("attach",{ticket,spawned});
      attached = true;
      stage = "wait";
      while (state.remaining > 0) {
        const left = Math.floor(state.remaining * 1000);
        const r = await listen(spawned.agent_id,left);
        if (!r.timed_out) {
          waited = r.status?.[spawned.agent_id];
          if (!followed && list[index].follow_up && typeof waited?.completed === "string") {
            stage = "follow";
            const ref = {ticket,agent_id:spawned.agent_id};
            const question = await command("follow",{...ref,first:waited.completed});
            const ack = await tools.multi_agent_v1__send_input(question);
            state = await command("sent",{...ref,submission_id:ack.submission_id});
            followed = true;
            waited = undefined;
            stage = "wait";
            continue;
          }
          break;
        }
        state = await command("poll",{ticket,agent_id:spawned.agent_id});
      }
    } catch (err) {
      if (!sent || (stage === "spawn" && /agent_thread_limit_reached/.test(String(err)))) {
        try {
          return await command("abort",{ticket,reason:sent ? "host_refused" : "launch_failed"});
        } catch { return pending(stage); }
      }
      // An indeterminate spawn or a lost attachment cannot be counted as a stopped task.
    } finally {
      if (spawned?.agent_id) {
        try { closed = await close({target:spawned.agent_id}); }
        catch { /* Keep the ledger slot reserved for manual reconciliation. */ }
      }
    }
    if (!attached || !closed || closed.previous_status === "not_found") return pending(stage);
    // Do not parse/re-encode the answer here. Python preserves the decimal literals.
    const previous = closed.previous_status;
    const discard = typeof waited?.completed !== "string" || previous?.completed !== waited.completed;
    try {
      const result = await command("settle",{ticket,agent_id:spawned.agent_id,closed,discard});
      return {id, agent_id:spawned.agent_id, status:result.status, summary:result.summary,
              alias:result.alias, posts:result.posts, live:result.live, post:result.post, post_error:result.post_error};
    } catch { return pending("settle"); }
  }
  async function reserve(batch) {
    const booked = await invoke(run + " --execute --backend desktop", batch);
    const tickets = booked.tickets;
    require(booked.status === "reserved" && booked.backend === "desktop" &&
            Array.isArray(tickets) && tickets.length === batch.length, "预留回执异常，先检查 pending");
    return tickets;
  }
  const initial = await reserve(list);
  const all = [];
  await Promise.all(initial.map(async(ticket,index)=>{
    for (let round = 1; round <= rounds; round++) {
      if (round > 1) {
        try { [ticket] = await reserve([list[index]]); }
        catch(e) { all.push({round,index,status:"blocked",summary:e.message}); return; }
      }
      const result = await one(ticket,index);
      all.push({...result,index,round});
      if (result.status !== "complete" ||
          !(result.live?.length || result.posts?.some(m=>m.status==="posted"))) break;
    }
  }));
  return all.sort((a,b)=>a.round-b.round || a.index-b.index);
})
