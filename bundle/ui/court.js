const player = $("#detailVideo");
const overlay = $("#detailCanvas");
const zones = ["深左","深中","深右","浅左","浅中","浅右"];
let courtState;

async function mediaTask(data, action, resume, onProgress) {
  const url = "/api/sessions/"+data.summary.id+"/"+action;
  let job = await api(url, resume ? {} : {method:"POST", body:{}});
  while (job.status==="running" && state.detail===data) {
    onProgress(job.percent);
    await new Promise(resolve=>setTimeout(resolve,750));
    job = await api(url);
  }
  if (job.status!=="done") throw new Error(job.error || "任务中断，请重试");
  return job;
}

function initPlayback(data) {
  const button = $("#repairVideo");
  const status = $("#repairStatus");
  $("#repairBar").hidden = false;
  button.disabled = false;
  let busy = false;
  let attempted = data.compatible;
  let timer;
  function load(time, rate, play) {
    const url = data.compatible ? fileUrl(data.summary.id,"playback.mp4") : data.video_url;
    status.textContent = data.compatible ? "正在加载兼容副本…" : "正在读取原片…";
    button.textContent = data.compatible ? "重新生成兼容副本" : "修复黑屏";
    function failure() {
      if (state.detail!==data || busy) return;
      if (!attempted) repair(false);
      else status.textContent = "未能显示画面，请重试修复或检查原片。";
    }
    player.onerror = failure;
    player.onloadeddata = () => {
      if (state.detail!==data || busy) return;
      clearTimeout(timer);
      if (!player.videoWidth) return failure();
      status.textContent = (data.compatible ? "兼容回放" : "原片回放")+" · "+player.videoWidth+" × "+player.videoHeight;
    };
    player.addEventListener("loadedmetadata",function ready(){
      if (state.detail!==data || busy) return;
      if (!player.videoWidth) return failure();
      player.currentTime = Math.min(time,player.duration || time);
      player.playbackRate = rate;
      if (play) player.play().catch(()=>{});
    },{once:true});
    player.src = url+"?t="+Date.now();
    player.load();
    player.playbackRate = rate;
    timer = setTimeout(()=>{
      if (player.readyState<2 && !document.hidden) failure();
    },15000);
  }
  async function repair(resume) {
    if (busy || state.detail!==data) return;
    busy = attempted = button.disabled = true;
    clearTimeout(timer);
    const play = !player.paused;
    player.pause();
    const time = player.currentTime;
    const rate = player.playbackRate;
    status.textContent = "正在准备本地兼容回放…";
    if (data.compatible) {
      player.removeAttribute("src");
      player.load();
    }
    try {
      await mediaTask(data,"repair",resume,p=>{
        status.textContent = "正在生成兼容副本 · "+p+"% · 原片和分析已保留";
      });
      if (state.detail!==data) return;
      data.compatible = true;
      load(time,rate,play);
    } catch (error) {
      if (state.detail===data) status.textContent = error.message;
    } finally {
      busy = false;
      if (state.detail===data) button.disabled = false;
    }
  }
  button.onclick = ()=>repair(false);
  if (data.repair.status==="running") repair(true);
  else load(0,1,false);
}

function renderCandidates() {
  const current = courtState;
  const events = current.events;
  $("#turns").replaceChildren();
  if (!current.scanning) {
    $("#scanStatus").textContent = !events ? "固定机位 · 本地扫描" : events.length ?
      events.length+" 个疑似落点 · 强弱表示轨迹清晰度" : "未找到连续转折，可手动点球追踪";
  }
  for (const event of events || []) {
    const button = document.createElement("button");
    const saved = current.rows.some(row=>Math.abs(row.t1-event.t)<.08);
    button.textContent = (saved?"✓ ":"")+event.t.toFixed(2)+" s · "+event.quality;
    button.setAttribute("aria-pressed",current.active===event);
    button.onclick = ()=>{
      player.pause();
      player.currentTime = event.t;
      current.active = event;
      current.points = event.points;
      current.start = null;
      current.candidate = event.t;
      current.bounce = {xy:event.xy,t:event.t};
      selectTool("");
      renderCandidates();
      player.scrollIntoView({block:"center"});
      toast("已预填疑似落点，请核对接地位置，再回退标出球点");
    };
    $("#turns").append(button);
  }
}

function loadCourt(data) {
  const rows = data.court || [];
  courtState = {
    events:data.candidates, id: data.summary.id, rows, corners: rows.at(-1)?.corners || [],
    mode: "", target: 1, points: [], fps: Number(data.meta?.source_fps || data.analysis?.video?.fps || 30)
  };
  const current = courtState;
  const scanButton = $("#scanBall");
  scanButton.disabled = false;
  async function scan(resume) {
    current.scanning = scanButton.disabled = true;
    $("#scanStatus").textContent = "正在读取原片…";
    try {
      const job = await mediaTask(data,"scan",resume,p=>{
        $("#scanStatus").textContent = "扫描中 · "+p+"%";
      });
      if (current!==courtState) return;
      current.events = job.candidates;
      current.scanning = false;
      renderCandidates();
    } catch(error) {
      if (current===courtState) $("#scanStatus").textContent = error.message;
    } finally {
      current.scanning = false;
      if (current===courtState) scanButton.disabled = false;
    }
  }
  scanButton.onclick = ()=>scan(false);
  if (data.scan.status==="running") scan(true);
  $("#courtPanel").hidden = !data.has_video;
  $("#courtPanel").open = false;
  $("#courtPanel").ontoggle = () => selectTool("");
  selectTool("");
  showShots();
}

function selectTool(mode) {
  courtState.mode = mode;
  overlay.style.pointerEvents = mode ? "auto" : "none";
  overlay.style.cursor = mode ? "crosshair" : "";
  if (mode) {
    player.pause();
    player.scrollIntoView({block:"center"});
  }
  const corner = ["远左","远右","近右","近左"][courtState.corners.length];
  const prompt = {seed:"请点选当前帧的黄绿色网球", start:"点击出球位置正下方的地面", bounce:"点击首次落地位置"};
  $("#courtStatus").textContent = prompt[mode] || (corner ? "还需标定 · "+corner : "四角已标定");
  $("#marks").textContent = ["start","bounce"].map((k,i)=>
    ["出球 ","落地 "][i]+(courtState[k] ? courtState[k].t.toFixed(3)+" s" : "待标记")).join("    /    ");
  if (mode) toast($("#courtStatus").textContent+" · Esc 取消");
  $("#candidate").disabled = !courtState.candidate;
  drawOverlay();
}

function drawCourt(ctx,w,h,time) {
  if (!courtState || !$("#courtPanel").open) return;
  function line(points,color,closed=false) {
    ctx.beginPath();
    ctx.lineWidth = Math.max(2,w/420);
    ctx.strokeStyle = ctx.fillStyle = color;
    for (const [x,y] of points) {
      ctx.lineTo(x*w,y*h);
      ctx.fillRect(x*w-3,y*h-3,6,6);
    }
    if (closed) ctx.closePath();
    ctx.stroke();
  }
  line(courtState.corners,"#63ebff",courtState.corners.length===4);
  const tail = courtState.points.filter(p=>p[0]<=time+.01 && p[0]>time-.45);
  line(tail.map(p=>p.slice(1)),"#edff45");
  for (const mark of [courtState.start,courtState.bounce]) {
    if (mark) line([mark.xy],"#ff8965");
  }
}

function showShots() {
  const stateNow = courtState;
  const rows = stateNow.rows;
  const kind = $("#direction").value;
  renderCandidates();
  $("#comparison").textContent = ["feed","return"].map(key=>{
    const group = rows.filter(r=>r.kind===key);
    const label = key==="feed"?"发球机来球":"个人回球";
    return label+" · "+group.length+" 球"+(group.length?" · 命中 "+Math.round(100*group.filter(r=>r.hit).length/group.length)+"%":"");
  }).join("　｜　");
  const selected = rows.filter(r=>r.kind===kind).sort((a,b)=>a.t1-b.t1);
  const hits = selected.filter(r=>r.hit).length;
  $("#targets").style.flexDirection = kind==="feed" ? "column-reverse" : "column";
  $("#targets").replaceChildren();
  for (const base of [0,3]) {
    const row = document.createElement("div");
    for (let i=base;i<base+3;i++) {
      const btn = document.createElement("button");
      btn.textContent = zones[i]+" · "+selected.filter(r=>r.zone===i).length;
      btn.setAttribute("aria-pressed",i===stateNow.target);
      btn.onclick = () => { stateNow.target=i; showShots(); };
      row.append(btn);
    }
    $("#targets").append(row);
  }
  $("#shotStats").textContent = selected.length
    ? "各球目标命中 "+hits+" / "+selected.length+"（"+Math.round(100*hits/selected.length)+"%） · 水平均速估算 "+(selected.reduce((s,r)=>s+r.speed,0)/selected.length).toFixed(1)+" km/h"
    : "数字为确认落点次数。深区靠近底线，浅区靠近球网。";
  if (selected.length>=6) {
    const mean = rows=>rows.reduce((sum,row)=>sum+row.speed,0)/rows.length;
    const diff = mean(selected.slice(-3))-mean(selected.slice(0,3));
    $("#shotStats").textContent += " · 末 3 球较前 3 球 "+(diff>0?"+":"")+diff.toFixed(1)+" km/h";
  }
  $("#shotLog").replaceChildren();
  for (const r of selected.slice().reverse()) {
    const btn = document.createElement("button");
    btn.textContent = r.t1.toFixed(2)+" s   "+zones[r.target]+" → "+(zones[r.zone] || "目标半场外")+"   "+r.speed+" km/h";
    btn.onclick = () => { player.pause(); player.currentTime=r.t1; };
    $("#shotLog").append(btn);
  }
  $("#undoShot").disabled = !rows.length;
  $("#undoShot").textContent = rows.length ? "撤销末球 · "+(rows.at(-1).kind==="feed"?"来球":"回球") : "撤销末球";
}

async function courtRequest(action,body) {
  const current = courtState;
  try {
    const result = await api("/api/sessions/"+current.id+"/"+action,{method:"POST",body});
    if (current !== courtState) return;
    if (action==="track") {
      current.points=result.points;
      current.candidate=result.candidate;
      selectTool("");
      $("#courtStatus").textContent = result.points.length<3 ? "追踪不足，请换帧重选或手动标记。" :
        "追踪 "+result.points.length+" 帧 · "+(result.candidate ? "请复核疑似落点" : "请手动确认落点");
      player.currentTime = result.points[0][0];
      $('[data-speed="0.25"]').click();
      player.play().catch(()=>{});
    } else {
      current.active=null;
      current.rows=result.rows;
      current.start=current.bounce=current.candidate=null;
      current.points=[];
      selectTool("");
      showShots();
    }
  } catch(error) { toast(error.message,"error"); }
}

overlay.onclick = e => {
  const rect=overlay.getBoundingClientRect();
  const xy=[(e.clientX-rect.left)/rect.width,(e.clientY-rect.top)/rect.height];
  const mode=courtState.mode;
  const t=player.currentTime;
  if (mode==="corner") {
    courtState.corners.push(xy);
    selectTool(courtState.corners.length<4 ? "corner" : "");
  } else {
    if (mode==="seed") courtRequest("track",{seed:xy,time:t});
    else if (mode) courtState[mode]={xy,t};
    selectTool("");
  }
};
$("#calibrate").onclick=()=>{courtState.corners=[]; selectTool("corner");};
$("#startMark").onclick=()=>selectTool("start");
$("#endMark").onclick=()=>selectTool("bounce");
$("#seed").onclick=()=>selectTool("seed");
$("#direction").onchange=showShots;
$("#candidate").onclick=()=>{player.pause(); player.currentTime=courtState.candidate;};
for (const step of [-1,1]) {
  $(step<0?"#prevFrame":"#nextFrame").onclick=()=>{
    player.pause();
    player.currentTime=Math.max(0,player.currentTime+step/courtState.fps);
  };
}
$("#saveShot").onclick=async e=>{
  const {corners,start,bounce,target}=courtState;
  if (corners.length!==4 || !start || !bounce) return toast("请完成四角、出球和落地标记。","error");
  const btn=e.currentTarget;
  btn.disabled=true;
  await courtRequest("court",{corners,start:start.xy,bounce:bounce.xy,t0:start.t,t1:bounce.t,target,kind:$("#direction").value});
  btn.disabled=false;
};
$("#undoShot").onclick=()=>courtRequest("undo",{});
document.addEventListener("keydown",e=>{
  if(e.key==="Escape" && courtState) selectTool("");
});
