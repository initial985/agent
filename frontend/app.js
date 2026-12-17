(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const USER_KEY = "lk_user";
  const USER_ID_KEY = "lk_user_id";

  function readLocalUser() {
    try {
      const raw = localStorage.getItem(USER_KEY);
      const user = raw ? JSON.parse(raw) : null;
      return user && typeof user === "object" ? user : {};
    } catch (e) {
      return {};
    }
  }

  function makeUserId() {
    if (window.crypto && window.crypto.randomUUID) return "anon-" + window.crypto.randomUUID();
    return "anon-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  const savedUser = readLocalUser();
  const initialUserId = savedUser.user_id || localStorage.getItem(USER_ID_KEY) || makeUserId();
  localStorage.setItem(USER_ID_KEY, initialUserId);

  const state = {
    nickname: savedUser.nickname || localStorage.getItem("lk_nickname") || "",
    userId: initialUserId,
    avatarUrl: savedUser.avatar_url || "",
    provider: savedUser.provider || "local",
    authConfig: null,
    memory: null,
    capabilities: null,
    sessionId: "",
    hasReport: false,
    mode: localStorage.getItem("lk_mode") || "search",
    thinkSessionId: "",
    streaming: false,
    userStance: "neutral",
    pendingTopic: null,
    history: loadHistoryData(initialUserId, true),
  };

  function persistUser() {
    localStorage.setItem(USER_ID_KEY, state.userId);
    localStorage.setItem("lk_nickname", state.nickname || "");
    localStorage.setItem(
      USER_KEY,
      JSON.stringify({
        user_id: state.userId,
        nickname: state.nickname,
        avatar_url: state.avatarUrl,
        provider: state.provider,
      })
    );
  }

  function hashText(text) {
    let h = 0;
    for (let i = 0; i < text.length; i++) h = (h * 31 + text.charCodeAt(i)) | 0;
    return Math.abs(h);
  }

  function buildUserAvatar(extraClass) {
    const size = extraClass || "h-8 w-8 text-[12px]";
    if (state.avatarUrl) {
      const img = document.createElement("img");
      img.src = state.avatarUrl;
      img.alt = state.nickname || "我";
      img.className = size + " shrink-0 rounded-full object-cover ring-2 ring-white shadow-sm";
      return img;
    }
    const box = document.createElement("div");
    const name = state.nickname || "知友";
    const palettes = [
      "from-sky-400 to-blue-500",
      "from-violet-400 to-indigo-500",
      "from-emerald-400 to-teal-500",
      "from-rose-400 to-pink-500",
      "from-amber-400 to-orange-500",
    ];
    box.className =
      size +
      " flex shrink-0 items-center justify-center rounded-full bg-gradient-to-br font-bold text-white ring-2 ring-white shadow-sm " +
      palettes[hashText(state.userId || name) % palettes.length];
    box.textContent = Array.from(name)[0] || "友";
    box.title = name;
    return box;
  }

  const chatList = $("chatList");
  const input = $("input");
  const sendBtn = $("sendBtn");

  const reportCard = $("reportCard");
  const reportEmpty = $("reportEmpty");
  const reportEmptyText = $("reportEmptyText");
  const reportEmptyDots = $("reportEmptyDots");
  const reportBody = $("reportBody");
  const evidencePanel = $("evidencePanel");

  const DEFAULT_EMPTY_TEXT = "看山正在等一个值得聊聊的话题";
  let sakuraCtl = null;

  function scrollToBottom() {
    chatList.scrollTop = chatList.scrollHeight;
  }

  function renderUser() {
    const loginBtn = $("loginBtn");
    const userArea = $("userArea");
    if (state.nickname) {
      loginBtn.classList.add("hidden");
      userArea.classList.remove("hidden");
      userArea.classList.add("flex");
      $("userGreeting").textContent = "你好，" + state.nickname;
      const avatarBox = $("userAvatar");
      avatarBox.innerHTML = "";
      avatarBox.appendChild(buildUserAvatar("h-8 w-8 text-[12px]"));
    } else {
      loginBtn.classList.remove("hidden");
      userArea.classList.add("hidden");
      userArea.classList.remove("flex");
    }
  }

  function paintModeButton(button, active) {
    if (!button) return;
    button.className =
      "mode-tab rounded-full px-3 py-1.5 text-[11.5px] font-semibold transition " +
      (active
        ? "bg-slate-700 text-white shadow-inner ring-1 ring-white/10"
        : "text-slate-400 hover:text-white");
  }

  function updateModeUI() {
    paintModeButton($("modeSearch"), state.mode === "search");
    paintModeButton($("modeThink"), state.mode === "thinking");
    const badge = $("modeBadge");
    if (badge) {
      badge.textContent = state.mode === "search" ? "检索模式" : "思考模式";
      badge.className =
        state.mode === "search"
          ? "rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-semibold text-zhihu"
          : "rounded-full bg-pink-50 px-2 py-0.5 text-[10px] font-semibold text-pink-500";
    }
    input.placeholder =
      state.mode === "search"
        ? "输入一个争议话题，比如：该不该躺平"
        : "和看山一直聊下去，也可以让我帮你查看文件、运行命令（需批准）";
    if (!state.hasReport) {
      showEmpty(
        state.mode === "search"
          ? DEFAULT_EMPTY_TEXT
          : "思考模式界面已就绪，推理功能正在补充中",
        false
      );
    }
    applyModeUI();
  }

  function setMode(mode) {
    if (mode !== "search" && mode !== "thinking") return;
    if (state.mode === mode) return;
    state.mode = mode;
    localStorage.setItem("lk_mode", mode);
    updateModeUI();
  }

  // ===== 思考模式：独立长对话 + 受控电脑操作 =====
  const THINK_HISTORY_PREFIX = "lk_think_msgs_";

  function thinkHistoryKey() {
    return THINK_HISTORY_PREFIX + (state.userId || "guest");
  }

  function loadThinkHistory() {
    try {
      const raw = localStorage.getItem(thinkHistoryKey());
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr : [];
    } catch (e) {
      return [];
    }
  }

  let thinkHistory = loadThinkHistory();

  function saveThinkHistory() {
    try {
      localStorage.setItem(thinkHistoryKey(), JSON.stringify(thinkHistory.slice(-40)));
    } catch (e) {
      /* 忽略本地存储异常 */
    }
  }

  function applyModeUI() {
    const think = state.mode === "thinking";
    document.body.classList.toggle("mode-thinking", think);
    document.body.classList.add("mode-swapping");
    setTimeout(() => document.body.classList.remove("mode-swapping"), 360);
    const rt = $("reportTitle");
    if (rt) rt.textContent = think ? "产物 · 具体内容" : "看山观察报告";
    const st = $("sourceTitle");
    if (st) {
      st.innerHTML = think
        ? '<span class="text-base">📁</span> 结构目录'
        : '<span class="text-base">🔗</span> 原文预览';
    }
    const ct = $("chatTitle");
    if (ct) ct.textContent = think ? "看山 · 思考模式" : "刘看山";
    renderThinkHistory();
    if (think) loadWorkspaceTree();
  }

  function thinkScroll() {
    const box = $("thinkChatList");
    if (box) box.scrollTop = box.scrollHeight;
  }

  function appendThinkBubble(role, text) {
    const box = $("thinkChatList");
    if (!box) return null;
    const wrap = document.createElement("div");
    wrap.className = "msg flex gap-2 " + (role === "user" ? "justify-end" : "");
    if (role === "assistant") {
      const avatar = document.createElement("img");
      avatar.src = "kanshan.webp";
      avatar.alt = "看山";
      avatar.className = "mt-0.5 h-8 w-8 shrink-0 rounded-full object-cover";
      wrap.appendChild(avatar);
    }
    const bubble = document.createElement("div");
    bubble.className =
      "bubble-prose max-w-[85%] px-4 py-3 text-[13.5px] shadow-sm " +
      (role === "user"
        ? "rounded-2xl rounded-tr-sm bg-zhihu text-white"
        : "rounded-2xl rounded-tl-sm bg-slate-50 text-slate-700");
    bubble.textContent = text || "";
    wrap.appendChild(bubble);
    box.appendChild(wrap);
    thinkScroll();
    return { wrap, bubble };
  }

  function renderThinkHistory() {
    const box = $("thinkChatList");
    if (!box) return;
    box.innerHTML = "";
    if (!thinkHistory.length && state.mode === "thinking") {
      appendThinkBubble(
        "assistant",
        "思考模式已开启。这里可以和我一直聊下去，也能在得到你批准后帮你查看文件、运行命令。右侧会实时显示我的推理与工具轨迹。"
      );
      return;
    }
    thinkHistory.forEach((m) => appendThinkBubble(m.role, m.content));
  }

  // ===== 思考模式：中栏产物查看器 + 右栏结构目录 =====
  const artifactStore = [];
  let artifactSeq = 0;

  function addArtifact(title, builder) {
    const tabs = $("artifactTabs");
    const body = $("artifactBody");
    const empty = $("artifactEmpty");
    if (!tabs || !body) return;
    const id = "art" + ++artifactSeq;
    artifactStore.push({ id, title, builder });
    const btn = document.createElement("button");
    btn.dataset.artId = id;
    btn.className = "artifact-tab max-w-[180px] truncate rounded-full border border-pink-100 bg-white px-2.5 py-1 text-[11px] text-slate-600";
    btn.textContent = title;
    btn.title = title;
    btn.addEventListener("click", () => activateArtifact(id));
    tabs.appendChild(btn);
    if (empty) empty.classList.add("hidden");
    activateArtifact(id);
  }

  function activateArtifact(id) {
    const tabs = $("artifactTabs");
    const body = $("artifactBody");
    const empty = $("artifactEmpty");
    const frame = $("artifactFrame");
    const item = artifactStore.find((a) => a.id === id);
    if (!item || !body) return;
    if (tabs) {
      tabs.querySelectorAll(".artifact-tab").forEach((b) => {
        const on = b.dataset.artId === id;
        b.className =
          "artifact-tab max-w-[180px] truncate rounded-full border px-2.5 py-1 text-[11px] " +
          (on ? "border-pink-300 bg-pink-100 font-semibold text-pink-600" : "border-pink-100 bg-white text-slate-600");
      });
    }
    if (frame) {
      frame.classList.add("hidden");
      frame.src = "about:blank";
    }
    if (empty) empty.classList.add("hidden");
    body.innerHTML = "";
    body.classList.remove("hidden");
    item.builder(body);
  }

  function openArtifactUrl(url) {
    if (!url) return;
    const body = $("artifactBody");
    const empty = $("artifactEmpty");
    const frame = $("artifactFrame");
    if (empty) empty.classList.add("hidden");
    if (body) body.classList.add("hidden");
    if (frame) {
      frame.classList.remove("hidden");
      frame.src = url;
    }
  }

  function renderArtifact(payload) {
    const name = payload.name || "tool";
    const data = payload.data || {};
    const ptitle = payload.title || name;
    if (name === "web_search") {
      const results = data.results || [];
      addArtifact("🔎 检索 · " + String(data.query || "").slice(0, 12), (body) => {
        const head = document.createElement("p");
        head.className = "text-[11px] text-slate-400";
        head.textContent = "通道 " + (data.provider || "-") + " · 命中 " + results.length + " 条";
        body.appendChild(head);
        results.forEach((r) => {
          const card = document.createElement("div");
          card.className = "rounded-xl border border-slate-100 bg-white p-2.5 shadow-sm";
          const link = document.createElement("button");
          link.className = "text-left text-[12px] font-semibold text-zhihu hover:underline";
          link.textContent = r.title || r.url || "（无标题）";
          link.addEventListener("click", () => openArtifactUrl(r.url));
          const u = document.createElement("p");
          u.className = "mt-0.5 truncate text-[10.5px] text-slate-400";
          u.textContent = r.url || "";
          const sn = document.createElement("p");
          sn.className = "mt-1 line-clamp-2 text-[11px] leading-relaxed text-slate-500";
          sn.textContent = r.snippet || "";
          card.appendChild(link);
          card.appendChild(u);
          card.appendChild(sn);
          body.appendChild(card);
        });
        if (!results.length) {
          const p = document.createElement("p");
          p.className = "text-[11.5px] text-slate-400";
          p.textContent = "本次未检到结果（可能触发反爬或网络受限，可配置搜索 API key）。";
          body.appendChild(p);
        }
      });
    } else if (name === "web_fetch") {
      addArtifact("🌐 网页 · " + String(data.title || "").slice(0, 12), (body) => {
        const t = document.createElement("h4");
        t.className = "text-[13px] font-bold text-slate-800";
        t.textContent = data.title || data.url || "网页";
        const meta = document.createElement("p");
        meta.className = "text-[10.5px] text-slate-400";
        meta.textContent = String(data.url || "") + (data.truncated ? " · 已截断" : "");
        const open = document.createElement("button");
        open.className = "mt-1 inline-flex items-center gap-1 rounded-full bg-zhihu px-2.5 py-1 text-[10.5px] font-semibold text-white";
        open.textContent = "在页内打开原文 ↗";
        open.addEventListener("click", () => openArtifactUrl(data.url));
        const pre = document.createElement("pre");
        pre.className =
          "thin-scroll mt-2 max-h-[55vh] overflow-auto whitespace-pre-wrap break-words rounded-xl bg-slate-50 p-3 text-[11.5px] leading-relaxed text-slate-700";
        pre.textContent = data.content || "（无正文）";
        body.appendChild(t);
        body.appendChild(meta);
        body.appendChild(open);
        body.appendChild(pre);
      });
    } else {
      addArtifact("🛠 " + ptitle, (body) => {
        const pre = document.createElement("pre");
        pre.className =
          "thin-scroll max-h-[60vh] overflow-auto whitespace-pre-wrap break-words rounded-xl bg-slate-50 p-3 text-[11.5px] text-slate-700";
        pre.textContent =
          data && Object.keys(data).length ? JSON.stringify(data, null, 2) : payload.summary || "（无数据）";
        body.appendChild(pre);
      });
    }
  }

  async function loadWorkspaceTree() {
    const list = $("workspaceTreeList");
    if (!list) return;
    list.innerHTML = '<p class="px-2 py-4 text-center text-[11px] text-slate-400">加载目录…</p>';
    try {
      const res = await fetch("/api/workspace/tree?path=.&depth=2");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || res.status);
      list.innerHTML = "";
      list.appendChild(renderTreeNode(data, 0));
    } catch (e) {
      list.innerHTML =
        '<p class="px-2 py-4 text-center text-[11px] text-red-400">目录加载失败：' +
        (e && e.message ? e.message : e) +
        "</p>";
    }
  }

  function renderTreeNode(node, depth) {
    const box = document.createElement("div");
    if (node.type === "file") {
      const btn = document.createElement("button");
      btn.className = "flex w-full items-center gap-1 rounded px-1.5 py-0.5 text-left hover:bg-pink-50";
      btn.style.paddingLeft = depth * 12 + 6 + "px";
      btn.textContent = "📄 " + node.name;
      btn.addEventListener("click", () => openWorkspaceFile(node.path, node.name));
      box.appendChild(btn);
      return box;
    }
    const row = document.createElement("button");
    row.className = "flex w-full items-center gap-1 rounded px-1.5 py-0.5 text-left font-semibold text-slate-700 hover:bg-pink-50";
    row.style.paddingLeft = depth * 12 + 2 + "px";
    row.textContent = "📁 " + node.name;
    const childBox = document.createElement("div");
    childBox.className = "hidden";
    (node.children || []).forEach((ch) => childBox.appendChild(renderTreeNode(ch, depth + 1)));
    row.addEventListener("click", () => {
      childBox.classList.toggle("hidden");
      row.textContent = (childBox.classList.contains("hidden") ? "📁 " : "📂 ") + node.name;
    });
    box.appendChild(row);
    box.appendChild(childBox);
    return box;
  }

  async function openWorkspaceFile(path, name) {
    try {
      const res = await fetch("/api/workspace/file?path=" + encodeURIComponent(path));
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || res.status);
      addArtifact("📄 " + String(name || path).slice(0, 16), (body) => {
        const meta = document.createElement("p");
        meta.className = "text-[10.5px] text-slate-400";
        meta.textContent = (data.path || path) + (data.truncated ? " · 已截断" : "");
        const pre = document.createElement("pre");
        pre.className =
          "thin-scroll max-h-[60vh] overflow-auto whitespace-pre-wrap break-words rounded-xl bg-slate-50 p-3 text-[11.5px] leading-relaxed text-slate-700";
        pre.textContent = data.content || "（空文件）";
        body.appendChild(meta);
        body.appendChild(pre);
      });
    } catch (e) {
      alert("打开文件失败：" + (e && e.message ? e.message : e));
    }
  }

  function appendThinkAssistant() {
    const node = appendThinkBubble("assistant", "…");
    const wrap = node.wrap;
    const bubble = node.bubble;
    // 思考过程折叠区（默认收起，工具轨迹不再逐条刷屏对话）
    const proc = document.createElement("details");
    proc.className = "think-process mb-1.5 rounded-xl border border-pink-100 bg-pink-50/50 px-2.5 py-1.5 text-[11px] text-pink-600";
    const sum = document.createElement("summary");
    sum.className = "flex cursor-pointer select-none items-center gap-1.5 font-semibold";
    const sumLabel = document.createElement("span");
    sumLabel.textContent = "🧠 思考过程";
    const sumStage = document.createElement("span");
    sumStage.className = "sum-stage truncate font-normal text-pink-400";
    const sumCount = document.createElement("span");
    sumCount.className = "ml-auto shrink-0 rounded-full bg-white/70 px-1.5 text-[10px] font-semibold text-pink-400";
    sumCount.textContent = "0 步";
    sum.appendChild(sumLabel);
    sum.appendChild(sumStage);
    sum.appendChild(sumCount);
    proc.appendChild(sum);
    const steps = document.createElement("div");
    steps.className = "mt-1.5 space-y-1 border-t border-pink-100/70 pt-1.5";
    proc.appendChild(steps);
    // 把 [过程折叠 + 正文] 竖排进头像右侧的列容器
    const col = document.createElement("div");
    col.className = "flex min-w-0 flex-1 flex-col";
    wrap.removeChild(bubble);
    col.appendChild(proc);
    col.appendChild(bubble);
    wrap.appendChild(col);

    let started = false;
    let stepCount = 0;
    return {
      addTrace(text, kind) {
        const line = document.createElement("div");
        line.className =
          "leading-relaxed " +
          (kind === "error" ? "text-red-500" : kind === "pending" ? "text-amber-600" : "text-pink-500");
        line.textContent = text;
        steps.appendChild(line);
        stepCount += 1;
        sumCount.textContent = stepCount + " 步";
      },
      appendToken(text) {
        if (!started) {
          started = true;
          bubble.textContent = "";
          bubble.classList.add("typing");
        }
        bubble.textContent += text;
        thinkScroll();
      },
      setStage(text) {
        sumStage.textContent = text || "";
        if (!started && !bubble.textContent.trim()) bubble.textContent = "看山正在思考…";
      },
      error(message) {
        started = true;
        bubble.classList.remove("typing");
        bubble.textContent = "⚠️ " + (message || "出错了");
      },
      done() {
        bubble.classList.remove("typing");
        if (!bubble.textContent) bubble.textContent = "（无回复）";
      },
    };
  }

  function addTrace(kind, node) {
    const list = $("thinkTraceList");
    if (!list) return;
    const card = document.createElement("div");
    card.className =
      "rounded-xl border px-3 py-2 text-[11.5px] " +
      (kind === "error"
        ? "border-red-100 bg-red-50 text-red-600"
        : kind === "pending"
        ? "border-amber-200 bg-amber-50 text-amber-700"
        : "border-pink-100 bg-white text-slate-600");
    card.appendChild(node);
    list.appendChild(card);
  }

  function addTraceLine(text, kind) {
    const p = document.createElement("p");
    p.className = "leading-relaxed";
    p.textContent = text;
    addTrace(kind, p);
  }

  function addWorkspace(title, text) {
    const list = $("thinkWorkspaceList");
    if (!list) return;
    const card = document.createElement("div");
    card.className = "rounded-xl border border-slate-200 bg-slate-50 p-3";
    const h = document.createElement("p");
    h.className = "mb-1 text-[11px] font-semibold text-pink-600";
    h.textContent = title;
    const pre = document.createElement("pre");
    pre.className =
      "thin-scroll max-h-60 overflow-auto whitespace-pre-wrap break-words text-[11.5px] text-slate-600";
    pre.textContent = text || "";
    card.appendChild(h);
    card.appendChild(pre);
    list.appendChild(card);
  }

  function addApprovalCard(data) {
    const box = document.createElement("div");
    const title = document.createElement("p");
    title.className = "font-semibold";
    title.textContent = "🔐 需要你批准：" + (data.title || data.name);
    const desc = document.createElement("pre");
    desc.className = "mt-1 whitespace-pre-wrap break-words text-[11px] text-amber-600";
    desc.textContent = JSON.stringify(data.arguments || {}, null, 2);
    const actions = document.createElement("div");
    actions.className = "mt-2 flex gap-2";
    const ok = document.createElement("button");
    ok.className = "rounded-lg bg-zhihu px-3 py-1 text-[11px] font-semibold text-white";
    ok.textContent = "批准执行";
    const no = document.createElement("button");
    no.className = "rounded-lg border border-slate-200 px-3 py-1 text-[11px] font-semibold text-slate-500";
    no.textContent = "拒绝";
    const decide = async (approved) => {
      ok.disabled = true;
      no.disabled = true;
      ok.textContent = approved ? "执行中…" : "已拒绝";
      const sid = data.session_id || state.thinkSessionId;
      const view = appendThinkAssistant();
      let assistantText = "";
      const orig = view.appendToken;
      view.appendToken = (t) => {
        assistantText += t;
        orig(t);
      };
      setStreaming(true);
      try {
        const res = await fetch("/api/think/approve", {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
          body: JSON.stringify({ session_id: sid, tool_call_id: data.tool_call_id, approved }),
        });
        await consumeThinkStream(res, view);
        if (approved) {
          ok.textContent = "已批准";
          no.remove();
        }
      } catch (e) {
        view.appendToken(thinkFallbackReply());
        addTraceLine("审核请求未成功，已给出过渡回答", "pending");
      } finally {
        setStreaming(false);
        view.done();
        if (assistantText.trim()) {
          thinkHistory.push({ role: "assistant", content: assistantText.trim() });
          saveThinkHistory();
        }
      }
    };
    ok.addEventListener("click", () => decide(true));
    no.addEventListener("click", () => decide(false));
    actions.appendChild(ok);
    actions.appendChild(no);
    box.appendChild(title);
    box.appendChild(desc);
    box.appendChild(actions);
    // 审批卡直接显示在对话区（可见，不折叠），避免被折叠的过程区遮住
    box.className = "max-w-[85%] rounded-2xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-[12px] text-amber-700 shadow-sm";
    const wrap = document.createElement("div");
    wrap.className = "msg flex gap-2";
    const avatar = document.createElement("img");
    avatar.src = "kanshan.webp";
    avatar.alt = "看山";
    avatar.className = "mt-0.5 h-8 w-8 shrink-0 rounded-full object-cover";
    wrap.appendChild(avatar);
    wrap.appendChild(box);
    const clist = $("thinkChatList");
    if (clist) {
      clist.appendChild(wrap);
      thinkScroll();
    }
  }

  function handleThinkEvent(chunk, view) {
    let event = "message";
    let data = "";
    chunk.split("\n").forEach((line) => {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    });
    if (!data) return;
    let payload;
    try {
      payload = JSON.parse(data);
    } catch (e) {
      return;
    }
    if (event === "intent") {
      view.addTrace(
        "🎯 意图：" + (payload.intent || "") + " · 风险 " + (payload.risk || "") +
          (payload.source ? " · " + payload.source : ""),
        "tool"
      );
    } else if (event === "session") {
      state.thinkSessionId = payload.session_id || state.thinkSessionId;
      if (payload.status === "need_approval") view.addTrace("⏸ 已暂停，等待你的权限审核", "pending");
    } else if (event === "hook") {
      view.addTrace("🪝 钩子 " + (payload.phase || "") + " · " + (payload.hook || ""), "tool");
    } else if (event === "stage") view.setStage(payload.text);
    else if (event === "token") view.appendToken(payload.text || "");
    else if (event === "tool") {
      view.addTrace(
        "🔧 " + (payload.title || payload.name) + " · " + (payload.summary || ""),
        payload.ok ? "tool" : "error"
      );
      renderArtifact(payload);
    } else if (event === "approval") addApprovalCard(payload);
    else if (event === "error") view.error(payload.message);
    else if (event === "done") view.done();
  }

  function thinkFallbackReply() {
    return [
      "当前调用 DeepSeek 大模型时访问火爆，需要稍作排队，我先给你一段可用的过渡回答：",
      "",
      "1. 可以稍等片刻后，把这条消息再发一次；",
      "2. 也可以把任务说得更具体，比如要读哪个文件、跑哪条命令、改哪段代码；",
      "3. 涉及写文件或运行命令时，我会先停下来请你批准，再执行。",
      "",
      "你的输入我已经记住了，模型恢复后可以顺着这里继续聊。",
    ].join("\n");
  }

  async function consumeThinkStream(res, view) {
    if (!res.ok) throw new Error("服务开小差了（" + res.status + "）");
    if (!res.body) throw new Error("当前浏览器不支持流式读取");
    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        handleThinkEvent(chunk, view);
      }
    }
    if (buffer.trim()) handleThinkEvent(buffer, view);
  }

  async function sendThink(raw) {
    if (state.streaming) return;
    const message = (raw || "").trim();
    if (!message) return;
    input.value = "";
    input.style.height = "auto";
    appendThinkBubble("user", message);
    const history = thinkHistory.map((m) => ({ role: m.role, content: m.content }));
    thinkHistory.push({ role: "user", content: message });
    saveThinkHistory();
    const view = appendThinkAssistant();
    let assistantText = "";
    const origAppend = view.appendToken;
    view.appendToken = (t) => {
      assistantText += t;
      origAppend(t);
    };
    setStreaming(true);
    try {
      const res = await fetch("/api/think/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify({
          message,
          nickname: state.nickname || "知友",
          user_id: state.userId,
          messages: history,
        }),
      });
      if (!res.ok) throw new Error("服务开小差了（" + res.status + "）");
      await consumeThinkStream(res, view);
    } catch (err) {
      view.appendToken(thinkFallbackReply());
    } finally {
      setStreaming(false);
      view.done();
      if (assistantText.trim()) {
        thinkHistory.push({ role: "assistant", content: assistantText.trim() });
        saveThinkHistory();
      }
    }
  }

  function resetThinkConversation() {
    thinkHistory = [];
    saveThinkHistory();
    artifactStore.length = 0;
    artifactSeq = 0;
    const tabs = $("artifactTabs");
    if (tabs) tabs.innerHTML = "";
    const body = $("artifactBody");
    if (body) {
      body.innerHTML = "";
      body.classList.add("hidden");
    }
    const empty = $("artifactEmpty");
    if (empty) empty.classList.remove("hidden");
    const frame = $("artifactFrame");
    if (frame) {
      frame.classList.add("hidden");
      frame.src = "about:blank";
    }
    renderThinkHistory();
  }

  function initSakuraLoader() {
    const loader = $("sakuraLoader");
    if (!loader) return;
    document.body.classList.add("loader-locked");

    const canvas = $("sakuraCanvas");
    const hint = $("sakuraHint");
    const loading = $("sakuraLoading");
    const bar = $("sakuraProgressBar");
    const progressText = $("sakuraProgressText");
    const authUser = $("sakuraAuthUser");
    const oauthBtn = $("sakuraOAuthBtn");
    const oauthBtnText = $("sakuraOAuthBtnText");
    const authStatus = $("sakuraAuthStatus");
    const ctx = canvas && canvas.getContext ? canvas.getContext("2d") : null;
    if (!ctx) return;

    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let width = 0;
    let height = 0;
    let dpr = 1;
    let raf = 0;
    let entering = false;
    let petals = [];
    let hoverPetal = null;
    let currentAuthUser = null;
    let oauthEnabled = null;
    const palette = ["255,183,197", "255,157,180", "255,205,215", "255,150,178", "255,196,206"];

    function rand(a, b) { return a + Math.random() * (b - a); }

    function resize() {
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.floor(width * dpr);
      canvas.height = Math.floor(height * dpr);
      canvas.style.width = width + "px";
      canvas.style.height = height + "px";
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function makePetal(initial) {
      const size = rand(12, 21);
      return {
        x: rand(0, width),
        y: initial ? rand(-height * 0.5, height * 0.9) : rand(-height * 0.3, -20),
        w: size * rand(0.5, 0.68),
        h: size * rand(0.55, 0.7),
        vx: rand(-0.25, 0.25),
        vy: rand(0.35, 0.95),
        rot: rand(0, Math.PI * 2),
        rotSpeed: rand(-0.02, 0.02),
        swingPhase: rand(0, Math.PI * 2),
        swingAmp: rand(0.3, 1.1),
        swaySpeed: rand(0.012, 0.03),
        alpha: rand(0.72, 0.98),
        color: palette[Math.floor(Math.random() * palette.length)],
        hover: 0,
        burst: 0,
        burstX: 0,
        burstY: 0,
      };
    }

    function resetPetals() {
      const count = reduceMotion ? 22 : window.innerWidth < 640 ? 32 : 48;
      petals = Array.from({ length: count }, () => makePetal(true));
    }

    function petalPath(w, h) {
      ctx.beginPath();
      ctx.moveTo(0, h);
      ctx.bezierCurveTo(-w, h * 0.2, -w, -h * 0.55, -w * 0.22, -h * 0.92);
      ctx.bezierCurveTo(-w * 0.1, -h * 0.6, w * 0.1, -h * 0.6, w * 0.22, -h * 0.92);
      ctx.bezierCurveTo(w, -h * 0.55, w, h * 0.2, 0, h);
      ctx.closePath();
    }

    function drawPetals() {
      ctx.clearRect(0, 0, width, height);
      for (const p of petals) {
        const scale = 1 + p.hover * 0.35 + p.burst * 1.6;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.rot);
        ctx.scale(scale, scale);
        const glow = p.hover * 0.85 + p.burst;
        if (glow > 0.01) {
          ctx.shadowColor = "rgba(255,140,175," + Math.min(1, glow) + ")";
          ctx.shadowBlur = 18 + p.burst * 40;
        } else {
          ctx.shadowColor = "rgba(255,150,180,0.5)";
          ctx.shadowBlur = 8;
        }
        const g = ctx.createLinearGradient(0, p.h, 0, -p.h);
        g.addColorStop(0, "rgba(" + p.color + "," + p.alpha + ")");
        g.addColorStop(0.55, "rgba(" + p.color + "," + (p.alpha * 0.95) + ")");
        g.addColorStop(1, "rgba(255,246,250," + p.alpha + ")");
        ctx.fillStyle = g;
        petalPath(p.w, p.h);
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.lineWidth = 1;
        ctx.strokeStyle = "rgba(255,255,255," + (0.35 + p.hover * 0.5) + ")";
        ctx.stroke();
        ctx.restore();
      }
      canvas.style.cursor = hoverPetal ? "pointer" : "default";
    }

    function updatePetal(p) {
      if (entering) {
        p.burst = Math.min(1.4, p.burst + 0.02);
        p.x += (p.burstX - p.x) * 0.05;
        p.y += (p.burstY - p.y) * 0.05;
        p.alpha = Math.max(0, p.alpha - 0.02);
        p.rot += p.rotSpeed * 3;
        return;
      }
      if (reduceMotion) {
        p.y += p.vy * 0.7;
        p.x += p.vx * 0.5;
      } else {
        p.swingPhase += p.swaySpeed;
        p.y += p.vy;
        p.x += p.vx + Math.sin(p.swingPhase) * p.swingAmp * 0.6;
        p.rot += p.rotSpeed + Math.sin(p.swingPhase) * 0.008;
      }
      if (p.y - p.h > height + 20) {
        p.y = rand(-60, -20);
        p.x = rand(0, width);
        p.vy = rand(0.35, 0.95);
      }
      if (p.x < -40) p.x = width + 40;
      if (p.x > width + 40) p.x = -40;
      const target = p === hoverPetal ? 1 : 0;
      p.hover += (target - p.hover) * 0.15;
    }

    function frame() {
      petals.forEach((p) => updatePetal(p));
      drawPetals();
      raf = requestAnimationFrame(frame);
    }

    function hitTest(clientX, clientY) {
      for (let i = petals.length - 1; i >= 0; i--) {
        const p = petals[i];
        const dx = clientX - p.x;
        const dy = clientY - p.y;
        const cos = Math.cos(-p.rot);
        const sin = Math.sin(-p.rot);
        const lx = dx * cos - dy * sin;
        const ly = dx * sin + dy * cos;
        const nx = lx / (p.w * 1.65);
        const ny = ly / (p.h * 1.65);
        if (nx * nx + ny * ny <= 1) return p;
      }
      return null;
    }

    function enterAgent(originX, originY, clickedPetal) {
      if (entering) return;
      entering = true;
      loader.classList.add("is-charging");
      if (hint) hint.textContent = "正在唤醒看山…";
      if (loading) loading.classList.remove("hidden");
      const bx = typeof originX === "number" ? originX : width / 2;
      const by = typeof originY === "number" ? originY : height / 2;
      petals.forEach((p) => { p.burstX = bx; p.burstY = by; });
      if (clickedPetal) clickedPetal.burst = Math.max(clickedPetal.burst, 0.6);
      const started = performance.now();
      function tick(now) {
        const ratio = Math.min(1, (now - started) / 1500);
        const percent = Math.floor(ratio * 100);
        if (bar) bar.style.width = percent + "%";
        if (progressText) {
          progressText.textContent =
            percent < 35 ? "正在收集樱瓣…" : percent < 76 ? "唤醒看山…" : "载入调解员…";
        }
        if (ratio < 1) requestAnimationFrame(tick);
      }
      requestAnimationFrame(tick);
      setTimeout(() => {
        if (bar) bar.style.width = "100%";
        if (progressText) progressText.textContent = "看山已就位";
      }, 1550);
      setTimeout(() => {
        loader.classList.add("is-leaving");
        document.body.classList.remove("loader-locked");
      }, 2150);
      setTimeout(() => {
        cancelAnimationFrame(raf);
        loader.remove();
      }, 3150);
    }

    function setAuthStatus(text) {
      if (authStatus) authStatus.textContent = text;
    }

    function paintAuth(user, enabled) {
      if (user !== undefined) currentAuthUser = user;
      if (typeof enabled === "boolean") oauthEnabled = enabled;
      if (authUser) {
        authUser.innerHTML = "";
        if (currentAuthUser && currentAuthUser.nickname) {
          const name = currentAuthUser.nickname;
          if (currentAuthUser.avatar_url) {
            const avatar = document.createElement("img");
            avatar.src = currentAuthUser.avatar_url;
            avatar.alt = name;
            avatar.className = "sakura-auth-avatar";
            authUser.appendChild(avatar);
          } else {
            const avatar = document.createElement("span");
            avatar.className = "sakura-auth-avatar";
            avatar.textContent = Array.from(name)[0] || "知";
            authUser.appendChild(avatar);
          }
          const label = document.createElement("span");
          label.className = "sakura-auth-name";
          label.textContent = "你好，" + name;
          authUser.appendChild(label);
          const tag = document.createElement("span");
          tag.className = "sakura-auth-tag";
          tag.textContent = currentAuthUser.provider === "zhihu" ? "知乎" : "已登录";
          authUser.appendChild(tag);
          authUser.hidden = false;
        } else {
          authUser.hidden = true;
        }
      }
      if (oauthBtn) oauthBtn.disabled = false;
      if (oauthBtnText) {
        oauthBtnText.textContent = currentAuthUser ? "切换知乎账号" : "知乎账号授权登录";
      }
      if (currentAuthUser) {
        setAuthStatus("授权成功，看山会记住你聊过的话题");
      } else if (oauthEnabled === false) {
        setAuthStatus("知乎 OAuth 尚未配置，可先点落樱进入");
      } else {
        setAuthStatus("授权后，看山会记住你聊过的话题");
      }
    }

    function setAuthPending(next) {
      if (oauthBtn) oauthBtn.disabled = !!next;
      if (oauthBtnText) {
        oauthBtnText.textContent = next
          ? "正在跳转知乎授权…"
          : currentAuthUser
            ? "切换知乎账号"
            : "知乎账号授权登录";
      }
    }

    function enterFromCenter() {
      if (!loader.isConnected) return;
      enterAgent(width / 2, height / 2, null);
    }

    if (oauthBtn) {
      oauthBtn.addEventListener("click", (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (entering) return;
        startZhihuOAuth({ fromLoader: true });
      });
    }

    canvas.addEventListener("pointermove", (event) => {
      if (entering) return;
      hoverPetal = hitTest(event.clientX, event.clientY);
    });
    canvas.addEventListener("pointerleave", () => { hoverPetal = null; });
    canvas.addEventListener("click", (event) => {
      if (entering) return;
      const hit = hitTest(event.clientX, event.clientY);
      enterAgent(event.clientX, event.clientY, hit);
    });
    if (hint) {
      hint.addEventListener("click", () => enterAgent(width / 2, height / 2, null));
    }
    window.addEventListener("keydown", (event) => {
      if (entering) return;
      if (event.key === "Enter" || event.key === " " || event.key === "Spacebar") {
        event.preventDefault();
        enterAgent(width / 2, height / 2, null);
      }
    });
    window.addEventListener("resize", () => {
      resize();
      if (!entering) resetPetals();
    });

    resize();
    resetPetals();
    raf = requestAnimationFrame(frame);

    return {
      updateAuth(user, options) {
        const enabled = options && typeof options.oauthEnabled === "boolean" ? options.oauthEnabled : undefined;
        paintAuth(user, enabled);
      },
      setPending: setAuthPending,
      setNotice: setAuthStatus,
      enter: enterFromCenter,
    };
  }

  async function loadAuthConfig() {
    try {
      const res = await fetch("/api/auth/config");
      if (!res.ok) return state.authConfig;
      state.authConfig = await res.json();
      const hint = $("oauthHint");
      const btn = $("zhihuOAuthBtn");
      if (state.authConfig.oauth_enabled) {
        hint.textContent = "授权后看山会记住你聊过的话题";
        btn.classList.remove("opacity-80");
      } else {
        hint.textContent = "后端未配置知乎 OAuth，可先用体验登录";
        btn.classList.add("opacity-80");
      }
      if (sakuraCtl) {
        sakuraCtl.updateAuth(undefined, { oauthEnabled: !!state.authConfig.oauth_enabled });
      }
    } catch (e) {
      // 保持体验登录可用
    }
    return state.authConfig;
  }

  function openLogin() {
    $("loginModal").classList.remove("hidden");
    $("loginModal").classList.add("flex");
    $("loginInput").value = state.nickname;
    loadAuthConfig();
    setTimeout(() => $("loginInput").focus(), 50);
  }

  async function startZhihuOAuth(options) {
    const fromLoader = !!(options && options.fromLoader);
    await loadAuthConfig();
    if (state.authConfig && state.authConfig.oauth_enabled) {
      if (fromLoader && sakuraCtl) sakuraCtl.setPending(true);
      setTimeout(() => {
        window.location.href = "/api/auth/zhihu/login";
      }, fromLoader ? 140 : 0);
      return;
    }
    if (fromLoader && sakuraCtl) {
      sakuraCtl.setNotice("知乎 OAuth 尚未配置，可先用落樱进入体验");
      return;
    }
    alert("知乎 OAuth 尚未配置。请在 .env 中填写 ZHIHU_OAUTH_CLIENT_ID 和 ZHIHU_OAUTH_CLIENT_SECRET。");
  }

  function closeLogin() {
    $("loginModal").classList.add("hidden");
    $("loginModal").classList.remove("flex");
  }

  async function confirmLogin() {
    const value = $("loginInput").value.trim();
    if (!value) {
      $("loginInput").classList.add("ring-2", "ring-red-200", "border-red-300");
      setTimeout(() => $("loginInput").classList.remove("ring-2", "ring-red-200", "border-red-300"), 900);
      return;
    }
    let user = { user_id: "dev:" + hashText(value).toString(16), nickname: value, avatar_url: "", provider: "demo" };
    try {
      const res = await fetch("/api/auth/dev-login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ nickname: value }),
      });
      if (res.ok) {
        const data = await res.json();
        user = {
          user_id: data.user_id || user.user_id,
          nickname: data.nickname || value,
          avatar_url: data.avatar_url || "",
          provider: data.provider || "demo",
        };
      }
    } catch (e) {
      // 后端不可用时仍允许本地体验登录
    }
    state.nickname = user.nickname;
    state.userId = user.user_id;
    state.avatarUrl = user.avatar_url;
    state.provider = user.provider;
    state.history = loadHistoryData(state.userId, true);
    state.sessionId = "";
    state.hasReport = false;
    persistUser();
    renderUser();
    closeLogin();
    loadMemory();
  }

  function updateStanceUI() {
    document.querySelectorAll("#stanceGroup [data-stance]").forEach((b) => {
      b.classList.toggle("active", b.dataset.stance === state.userStance);
    });
  }

  function updateClarifyHint() {
    const hint = $("clarifyHint");
    if (state.pendingTopic) {
      hint.classList.remove("hidden");
      hint.textContent = "看山在等你回答「" + state.pendingTopic + "」——直接把答案发给我就行";
    } else {
      hint.classList.add("hidden");
      hint.textContent = "";
    }
  }

  function appendUserMsg(text) {
    const wrap = document.createElement("div");
    wrap.className = "msg flex items-end justify-end gap-2";
    const bubble = document.createElement("div");
    bubble.className = "max-w-[82%] rounded-2xl rounded-tr-sm bg-zhihu px-4 py-2.5 text-[13.5px] text-white shadow-md shadow-blue-200/40 bubble-prose";
    bubble.textContent = text;
    const avatar = buildUserAvatar("h-8 w-8 text-[12px]");
    wrap.appendChild(bubble);
    wrap.appendChild(avatar);
    chatList.appendChild(wrap);
    scrollToBottom();
  }

  function appendAssistantMsg() {
    const wrap = document.createElement("div");
    wrap.className = "msg flex gap-2";

    const avatar = document.createElement("img");
    avatar.src = "kanshan.webp";
    avatar.alt = "刘看山";
    avatar.className = "mt-0.5 h-8 w-8 shrink-0 rounded-full object-cover";

    const bubble = document.createElement("div");
    bubble.className = "max-w-[85%] rounded-2xl rounded-tl-sm bg-slate-50 px-4 py-3 text-[13.5px] text-slate-700 shadow-sm";

    const thinking = document.createElement("div");
    thinking.className = "flex items-center gap-1.5 text-[12.5px] text-slate-400";
    const thinkingText = document.createElement("span");
    thinkingText.textContent = "看山正在思考";
    thinking.appendChild(thinkingText);
    for (let i = 0; i < 3; i++) {
      const dot = document.createElement("span");
      dot.className = "dot text-base font-bold text-zhihu";
      dot.textContent = "·";
      thinking.appendChild(dot);
    }

    const trace = document.createElement("div");
    trace.className = "mb-2 hidden rounded-xl border border-blue-100 bg-blue-50/40 p-2.5 text-[11px] text-slate-500";
    const traceTitle = document.createElement("div");
    traceTitle.className = "mb-1 flex cursor-pointer select-none items-center gap-1 font-semibold text-zhihu";
    const traceTitleText = document.createElement("span");
    traceTitleText.textContent = "看山的思考过程";
    const traceToggle = document.createElement("span");
    traceToggle.className = "ml-auto text-slate-400";
    traceToggle.textContent = "收起";
    traceTitle.appendChild(traceTitleText);
    traceTitle.appendChild(traceToggle);
    const traceList = document.createElement("div");
    traceList.className = "thin-scroll max-h-56 space-y-1 overflow-y-auto pr-1";
    traceTitle.addEventListener("click", () => {
      const collapsed = traceList.classList.toggle("hidden");
      traceToggle.textContent = collapsed ? "展开" : "收起";
    });
    trace.appendChild(traceTitle);
    trace.appendChild(traceList);

    const content = document.createElement("div");
    content.className = "bubble-prose hidden";

    bubble.appendChild(trace);
    bubble.appendChild(thinking);
    bubble.appendChild(content);
    wrap.appendChild(avatar);
    wrap.appendChild(bubble);
    chatList.appendChild(wrap);
    scrollToBottom();

    let started = false;

    return {
      setStage(text) {
        if (!started) thinkingText.textContent = text;
      },
      showPlan(steps) {
        trace.classList.remove("hidden");
        traceList.innerHTML = "";
        (steps || []).forEach((step, i) => {
          const row = document.createElement("div");
          row.className = "flex gap-1.5";
          const idx = document.createElement("span");
          idx.className = "shrink-0 text-slate-300";
          idx.textContent = i + 1 + ".";
          const txt = document.createElement("span");
          txt.textContent = step;
          row.appendChild(idx);
          row.appendChild(txt);
          traceList.appendChild(row);
        });
        scrollToBottom();
      },
      addTrace(text, tone) {
        trace.classList.remove("hidden");
        const row = document.createElement("div");
        row.className =
          "flex gap-1.5 " +
          (tone === "ok" ? "text-emerald-600" : tone === "warn" ? "text-amber-600" : "text-slate-500");
        const arrow = document.createElement("span");
        arrow.className = "shrink-0";
        arrow.textContent = "→";
        const txt = document.createElement("span");
        txt.textContent = text;
        row.appendChild(arrow);
        row.appendChild(txt);
        traceList.appendChild(row);
        scrollToBottom();
      },
      addThought(text) {
        trace.classList.remove("hidden");
        const row = document.createElement("div");
        row.className = "flex gap-1.5 text-slate-500";
        const dot = document.createElement("span");
        dot.className = "shrink-0 text-slate-300";
        dot.textContent = "·";
        const txt = document.createElement("span");
        txt.textContent = text;
        row.appendChild(dot);
        row.appendChild(txt);
        traceList.appendChild(row);
        scrollToBottom();
      },
      appendToken(t) {
        if (!started) {
          started = true;
          thinking.classList.add("hidden");
          content.classList.remove("hidden");
          content.classList.add("typing");
        }
        content.textContent += t;
        scrollToBottom();
      },
      done() {
        content.classList.remove("typing");
      },
      error(message) {
        if (!started) {
          thinking.classList.add("hidden");
          content.classList.remove("hidden");
        }
        content.classList.remove("typing");
        content.classList.add("text-red-500");
        content.textContent += "\n（看山卡壳了：" + message + "）";
        scrollToBottom();
      },
    };
  }

  function showEmpty(text, dots) {
    reportEmpty.classList.remove("hidden");
    reportBody.classList.add("hidden");
    evidencePanel.classList.add("hidden");
    reportEmptyText.textContent = text || DEFAULT_EMPTY_TEXT;
    if (dots) reportEmptyDots.classList.remove("hidden");
    else reportEmptyDots.classList.add("hidden");
  }

  function showReportBody() {
    reportEmpty.classList.add("hidden");
    evidencePanel.classList.add("hidden");
    reportBody.classList.remove("hidden");
  }

  function showEvidencePanel() {
    reportEmpty.classList.add("hidden");
    reportBody.classList.add("hidden");
    evidencePanel.classList.remove("hidden");
  }

  function resetReport(loading) {
    closeSourceViewer();
    showEmpty(loading ? "看山正在观察这场争论…" : DEFAULT_EMPTY_TEXT, !!loading);
  }

  function renderList(listEl, countEl, points, emptyText) {
    listEl.innerHTML = "";
    countEl.textContent = points.length;
    if (!points.length) {
      const li = document.createElement("li");
      li.className = "text-slate-400";
      li.textContent = emptyText;
      listEl.appendChild(li);
      return;
    }
    points.forEach((p) => {
      const li = document.createElement("li");
      li.className = "flex gap-1.5";
      const dot = document.createElement("span");
      dot.className = "mt-1.5 h-1 w-1 shrink-0 rounded-full bg-slate-300";
      const span = document.createElement("span");
      span.textContent = p;
      li.appendChild(dot);
      li.appendChild(span);
      listEl.appendChild(li);
    });
  }

  function renderEmotion(emotion) {
    const score = Number(emotion.score) || 0;
    const level = emotion.level || "mid";
    $("tempScore").textContent = score;
    $("tempLabel").textContent = emotion.label || "—";
    $("tempIcon").textContent = level === "high" ? "🟥" : level === "mid" ? "🟡" : "🟢";

    const bar = $("tempBar");
    bar.className = "temp-fill h-full rounded-full " + level;
    requestAnimationFrame(() => {
      bar.style.width = score + "%";
    });

    const dims = $("tempDims");
    dims.innerHTML = "";
    const map = emotion.dimensions || {};
    Object.keys(map).forEach((key) => {
      const val = Math.max(0, Math.min(100, Number(map[key]) || 0));
      const row = document.createElement("div");
      row.className = "flex items-center gap-2 text-[10.5px] text-slate-400";
      const label = document.createElement("span");
      label.className = "w-11 shrink-0";
      label.textContent = key;
      const track = document.createElement("div");
      track.className = "h-1.5 flex-1 overflow-hidden rounded-full bg-slate-200";
      const fill = document.createElement("div");
      fill.className = "h-full rounded-full bg-zhihu/60";
      fill.style.width = val + "%";
      const num = document.createElement("span");
      num.className = "w-6 shrink-0 text-right text-slate-400";
      num.textContent = val;
      track.appendChild(fill);
      row.appendChild(label);
      row.appendChild(track);
      row.appendChild(num);
      dims.appendChild(row);
    });
  }

  function renderSpectrum(spectrum) {
    const pro = Number(spectrum.pro) || 0;
    const con = Number(spectrum.con) || 0;
    const neutral = Number(spectrum.neutral) || 0;
    const total = pro + con + neutral || 1;
    $("spectrumPro").style.width = (pro / total) * 100 + "%";
    $("spectrumNeutral").style.width = (neutral / total) * 100 + "%";
    $("spectrumCon").style.width = (con / total) * 100 + "%";
    $("spectrumProNum").textContent = pro;
    $("spectrumNeutralNum").textContent = neutral;
    $("spectrumConNum").textContent = con;
  }

  function renderFallacies(fallacies) {
    const box = $("fallacyList");
    const cloud = $("fallacyCloud");
    box.innerHTML = "";
    cloud.innerHTML = "";

    if (!fallacies || !fallacies.length) {
      const p = document.createElement("p");
      p.className = "text-[12px] text-slate-400";
      p.textContent = "这场讨论难得地干净，看山没抓到明显的逻辑漏洞。";
      box.appendChild(p);
      return;
    }

    const sizes = ["text-[15px]", "text-[13px]", "text-[11px]", "text-[11px]"];
    const colors = ["bg-red-50 text-red-500", "bg-amber-50 text-amber-600", "bg-blue-50 text-blue-500", "bg-slate-100 text-slate-500"];
    fallacies.forEach((f, i) => {
      const tag = document.createElement("span");
      tag.className = "cloud-tag rounded-full px-3 py-1 font-semibold " + sizes[i % sizes.length] + " " + colors[i % colors.length];
      tag.textContent = f.name;
      cloud.appendChild(tag);
    });

    fallacies.forEach((f) => {
      const card = document.createElement("div");
      card.className = "fallacy-card rounded-xl border border-slate-100 bg-white p-3";
      const head = document.createElement("div");
      head.className = "mb-1 flex items-center gap-2";
      const badge = document.createElement("span");
      badge.className = "rounded-full bg-red-50 px-2 py-0.5 text-[10px] font-bold text-red-500";
      badge.textContent = f.name;
      const side = document.createElement("span");
      side.className = "text-[10px] text-slate-300";
      side.textContent = f.side === "pro" ? "正方侧" : f.side === "con" ? "反方侧" : "双方都有";
      head.appendChild(badge);
      head.appendChild(side);
      const detail = document.createElement("p");
      detail.className = "text-[11.5px] leading-relaxed text-slate-500";
      detail.textContent = f.detail;
      card.appendChild(head);
      card.appendChild(detail);
      box.appendChild(card);
    });
  }

  function renderBias(bias) {
    const card = $("biasCard");
    if (bias && bias.title) {
      card.classList.remove("hidden");
      $("biasTitle").textContent = bias.title;
      $("biasDetail").textContent = bias.detail || "";
    } else {
      card.classList.add("hidden");
    }
  }

  function renderReply(text) {
    const card = $("replyCard");
    if (text) {
      card.classList.remove("hidden");
      $("replyText").textContent = text;
    } else {
      card.classList.add("hidden");
    }
  }

  function renderSafety(safety) {
    const banner = $("safetyBanner");
    if (safety && safety.flagged && safety.note) {
      banner.classList.remove("hidden");
      $("safetyText").textContent = safety.note;
    } else {
      banner.classList.add("hidden");
    }
  }

  function renderCritic(critic) {
    const badge = $("criticBadge");
    if (critic && critic.note) {
      badge.classList.remove("hidden");
      $("criticText").textContent = critic.note;
    } else {
      badge.classList.add("hidden");
    }
  }

  function openSourceViewer(item) {
    if (!item) return;
    $("svTitle").textContent = item.title || "原文";
    const stanceText = item.stance === "pro" ? "正方" : item.stance === "con" ? "反方" : "中立";
    $("svMeta").textContent = (item.author || "知乎用户") + " · " + stanceText + " · 赞 " + (item.votes || 0);
    $("svText").textContent = item.excerpt || "（该条暂无可展示的摘要，可点击下方按钮打开知乎原文）";
    const link = $("svLink");
    if (item.url) {
      link.href = item.url;
      link.classList.remove("hidden");
    } else {
      link.classList.add("hidden");
    }
    $("sourceViewer").classList.remove("hidden");
    $("sourceEmpty").classList.add("hidden");
  }

  function closeSourceViewer() {
    $("sourceViewer").classList.add("hidden");
    $("sourceEmpty").classList.remove("hidden");
  }

  function renderRagCitations(items) {
    const card = $("ragCard");
    const list = $("ragList");
    if (!card || !list) return;
    list.innerHTML = "";
    const all = items || [];
    $("ragCount").textContent = all.length + " 条";
    if (!all.length) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    all.forEach((item) => {
      const row = document.createElement("div");
      row.className = "flex items-start gap-2 rounded-xl bg-white px-2.5 py-2 text-[11px] shadow-sm";
      const badge = document.createElement("span");
      badge.className = "shrink-0 rounded-full bg-violet-100 px-1.5 py-0.5 text-[9px] font-semibold text-violet-500";
      badge.textContent = item.category || "知识";
      const text = document.createElement("span");
      text.className = "leading-relaxed text-slate-600";
      text.textContent = item.title || item.id || "";
      row.appendChild(badge);
      row.appendChild(text);
      list.appendChild(row);
    });
  }

  function renderSources(sources) {
    const list = $("sourcesList");
    list.innerHTML = "";
    const all = sources || [];
    $("sourcesCount").textContent = all.length + " 条";
    all.slice(0, 6).forEach((s) => {
      const li = document.createElement("li");
      li.className = "cursor-pointer rounded-lg bg-white p-2.5 text-[11.5px] shadow-sm transition hover:shadow hover:ring-1 hover:ring-blue-100";
      const title = document.createElement("div");
      title.className = "font-semibold text-slate-700";
      title.textContent = s.title;
      const meta = document.createElement("div");
      meta.className = "mt-0.5 flex items-center gap-2 text-[10px] text-slate-400";
      const stanceText = s.stance === "pro" ? "正方" : s.stance === "con" ? "反方" : "中立";
      meta.textContent =
        (s.author || "知乎用户") + " · " + stanceText + " · 赞 " + (s.votes || 0) + " · 评论 " + (s.comments || 0);
      li.appendChild(title);
      li.appendChild(meta);
      (s.top_comments || []).slice(0, 1).forEach((c) => {
        const p = document.createElement("p");
        p.className = "mt-1 line-clamp-2 rounded-md bg-slate-50 px-2 py-1 text-[10.5px] leading-relaxed text-slate-500";
        p.textContent = "精选评论：" + c;
        li.appendChild(p);
      });
      li.addEventListener("click", () => openSourceViewer(s));
      list.appendChild(li);
    });
  }

  function renderReport(r) {
    if (!r) return;
    if (r.no_data) {
      showEmpty("看山没找到知友们的深度讨论", false);
      return;
    }

    showReportBody();

    $("topicName").textContent = r.topic || "—";
    const engineBadge = $("engineBadge");
    if (r.engine === "llm") {
      engineBadge.textContent = "DeepSeek 生成";
      engineBadge.className = "ml-auto shrink-0 rounded-full bg-blue-50 px-2 py-0.5 text-[10px] font-semibold text-zhihu";
    } else {
      engineBadge.textContent = "规则模式";
      engineBadge.className = "ml-auto shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-400";
    }
    renderSafety(r.safety);
    renderCritic(r.critic);
    renderEmotion(r.emotion || {});
    renderSpectrum(r.spectrum || {});
    renderList($("proList"), $("proCount"), r.pro || [], "这一方暂时没被听见");
    renderList($("conList"), $("conCount"), r.con || [], "这一方暂时没被听见");
    renderFallacies(r.fallacies || []);
    renderBias(r.bias_check);
    $("reflectionText").textContent = r.reflection || "看山还在想，该问你点什么。";
    renderReply(r.reply_script);
    renderRagCitations(r.rag_citations || []);
    renderSources(r.sources || []);
  }

  function handleSseChunk(chunk, view, message) {
    let event = "message";
    let data = "";
    chunk.split("\n").forEach((line) => {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    });
    if (!data) return;
    let payload;
    try {
      payload = JSON.parse(data);
    } catch (e) {
      return;
    }
    if (event === "stage") view.setStage(payload.text);
    else if (event === "plan") view.showPlan(payload.steps);
    else if (event === "thought") view.addThought(payload.text);
    else if (event === "skill") {
      view.addTrace(
        "⚙️ Skill · " + payload.name + " · " + payload.summary + " · " + payload.elapsed_ms + "ms",
        payload.ok ? "ok" : "warn"
      );
    } else if (event === "round") view.addTrace("第 " + payload.round + " 轮检索，累计 " + payload.total + " 条讨论", "ok");
    else if (event === "rework") view.addTrace("发现问题，返工重写：" + (payload.reason || ""), "warn");
    else if (event === "token") view.appendToken(payload.text);
    else if (event === "session") {
      state.sessionId = payload.session_id || "";
    } else if (event === "report") {
      state.hasReport = !payload.no_data;
      renderReport(payload);
      if (!payload.no_data) saveHistory(payload);
    } else if (event === "clarify") {
      state.sessionId = "";
      state.hasReport = false;
      state.pendingTopic = message;
      updateClarifyHint();
      reportBody.classList.add("hidden");
      reportEmpty.classList.remove("hidden");
      reportEmptyText.textContent = "看山在等你回答上面的追问";
      reportEmptyDots.classList.add("hidden");
      view.done();
    } else if (event === "done") view.done();
    else if (event === "error") view.error(payload.message);
  }

  async function streamChat(message, clarifyContext, view) {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({
        message: message,
        nickname: state.nickname || "知友",
        user_id: state.userId,
        session_id: state.sessionId || "",
        mode: state.mode,
        user_stance: state.userStance,
        clarify_context: clarifyContext || "",
      }),
    });
    if (!res.ok) throw new Error("服务开小差了（" + res.status + "）");
    if (!res.body) throw new Error("当前浏览器不支持流式读取");

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        handleSseChunk(chunk, view, message);
      }
    }
    if (buffer.trim()) handleSseChunk(buffer, view, message);
  }

  const DEFAULT_TOPICS = ["该不该躺平", "AI会取代人吗", "年轻人该不该买房", "要不要读研", "职场是否应该内卷"];

  function renderTopicChips(items) {
    const box = $("topicChips");
    box.innerHTML = "";
    items.forEach((item) => {
      const title = typeof item === "string" ? item : item.title;
      const summary = typeof item === "string" ? "" : item.summary || "";
      if (!title) return;
      const btn = document.createElement("button");
      btn.className =
        "chip max-w-[230px] truncate rounded-full border border-blue-100 bg-white px-3 py-1.5 text-[12px] text-slate-600";
      btn.dataset.topic = title;
      btn.dataset.summary = summary;
      btn.title = title;
      btn.textContent = title;
      box.appendChild(btn);
    });
  }

  async function loadHotTopics() {
    try {
      const res = await fetch("/api/hot?limit=10");
      if (!res.ok) return;
      const data = await res.json();
      if (state.streaming) return;
      const items = (data.items || []).filter((i) => i && i.title);
      if (!items.length) return;
      renderTopicChips(items.slice(0, 6));
      const label = $("topicLabel");
      if (label) {
        const now = new Date();
        const hh = String(now.getHours()).padStart(2, "0");
        const mm = String(now.getMinutes()).padStart(2, "0");
        label.textContent = "知乎实时热榜 · " + hh + ":" + mm;
      }
    } catch (e) {
      // 网络异常时保留现有话题
    }
  }

  function setStreaming(on) {
    state.streaming = on;
    sendBtn.disabled = on;
    document.querySelectorAll("#topicChips button").forEach((b) => (b.disabled = on));
  }

  async function prepare(message, clarifyContext, hotSummary) {
    const res = await fetch("/api/prepare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: message,
        nickname: state.nickname || "知友",
        user_id: state.userId,
        user_stance: state.userStance,
        clarify_context: clarifyContext || "",
        hot_summary: hotSummary || "",
      }),
    });
    if (!res.ok) throw new Error("服务开小差了（" + res.status + "）");
    return res.json();
  }

  function renderEvidence(data) {
    const all = data.evidence || [];
    const ev = all.slice(0, 6);
    $("evCount").textContent = all.length;
    const srcEl = $("evSource");
    if (data.data_source === "real") {
      srcEl.textContent = "知乎真实数据";
      srcEl.className = "rounded-full bg-emerald-50 px-2 py-0.5 text-[9.5px] font-semibold text-emerald-600";
      srcEl.title = "";
    } else if (data.data_source === "hot") {
      srcEl.textContent = "热榜摘要";
      srcEl.className = "rounded-full bg-blue-50 px-2 py-0.5 text-[9.5px] font-semibold text-zhihu";
      srcEl.title = "";
    } else {
      srcEl.textContent = "示例数据";
      srcEl.className = "rounded-full bg-amber-50 px-2 py-0.5 text-[9.5px] font-semibold text-amber-600";
      srcEl.title = data.zhihu_error || "真实接口不可用，当前为示例数据";
    }
    $("evRounds").textContent = "检索 " + (data.rounds || 1) + " 轮";
    const sp = data.spectrum || {};
    const total = (sp.pro || 0) + (sp.con || 0) + (sp.neutral || 0) || 1;
    $("evPro").style.width = ((sp.pro || 0) / total) * 100 + "%";
    $("evNeutral").style.width = ((sp.neutral || 0) / total) * 100 + "%";
    $("evCon").style.width = ((sp.con || 0) / total) * 100 + "%";
    $("evProNum").textContent = sp.pro || 0;
    $("evNeutralNum").textContent = sp.neutral || 0;
    $("evConNum").textContent = sp.con || 0;

    const list = $("evList");
    list.innerHTML = "";
    ev.forEach((item) => {
      const li = document.createElement("li");
      li.className = "rounded-xl border border-slate-100 bg-white p-2.5 text-[11.5px] shadow-sm";
      const top = document.createElement("div");
      top.className = "flex items-start gap-2";
      const title = document.createElement("span");
      title.className = "font-semibold text-slate-700";
      title.textContent = item.title || "（无标题）";
      const stanceText = item.stance === "pro" ? "正方" : item.stance === "con" ? "反方" : "中立";
      const stanceCls =
        item.stance === "pro"
          ? "bg-red-50 text-pro"
          : item.stance === "con"
          ? "bg-blue-50 text-con"
          : "bg-slate-100 text-slate-400";
      const badge = document.createElement("span");
      badge.className = "ml-auto shrink-0 rounded-full px-2 py-0.5 text-[9.5px] font-semibold " + stanceCls;
      badge.textContent = stanceText;
      top.appendChild(title);
      top.appendChild(badge);
      const meta = document.createElement("div");
      meta.className = "mt-0.5 text-[10px] text-slate-400";
      meta.textContent =
        (item.author || "知乎用户") + " · 赞 " + (item.votes || 0) + " · 评论 " + (item.comments || 0);
      const excerpt = document.createElement("p");
      excerpt.className = "mt-1 line-clamp-2 leading-relaxed text-slate-500";
      excerpt.textContent = item.excerpt || "";
      li.appendChild(top);
      li.appendChild(meta);
      li.appendChild(excerpt);
      (item.top_comments || []).slice(0, 1).forEach((c) => {
        const p = document.createElement("p");
        p.className = "mt-1 line-clamp-2 rounded-md bg-slate-50 px-2 py-1 text-[10.5px] leading-relaxed text-slate-500";
        p.textContent = "精选评论：" + c;
        li.appendChild(p);
      });
      li.classList.add("cursor-pointer", "transition", "hover:border-zhihu");
      li.addEventListener("click", () => openSourceViewer(item));
      list.appendChild(li);
    });
    if (all.length > ev.length) {
      const more = document.createElement("li");
      more.className = "py-1 text-center text-[10px] text-slate-300";
      more.textContent = "仅展示高赞前 " + ev.length + " 条，统计基于 " + all.length + " 条讨论";
      list.appendChild(more);
    }
    showEvidencePanel();
  }

  async function streamConfirm(sessionId, supplement, view) {
    const res = await fetch("/api/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify({
        session_id: sessionId,
        nickname: state.nickname || "知友",
        user_id: state.userId,
        user_stance: state.userStance,
        supplement: supplement || "",
      }),
    });
    if (!res.ok) throw new Error("服务开小差了（" + res.status + "）");
    if (!res.body) throw new Error("当前浏览器不支持流式读取");

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        handleSseChunk(chunk, view, "");
      }
    }
    if (buffer.trim()) handleSseChunk(buffer, view, "");
  }

  function handlePrepare(data, message, view) {
    if (data.type === "clarify") {
      state.pendingTopic = message;
      updateClarifyHint();
      if (data.question) view.appendToken(data.question);
      view.done();
      showEmpty("看山在等你回答上面的追问", false);
      return;
    }
    if (data.type === "no_data") {
      if (data.message) view.appendToken(data.message);
      view.done();
      showEmpty("看山没找到知友们的深度讨论", false);
      return;
    }
    if (data.type === "qa" || data.type === "chat" || data.type === "gossip") {
      (data.thoughts || []).forEach((t) => view.addThought(t.text));
      if (data.answer) view.appendToken(data.answer);
      view.done();
      showEmpty(
        data.type === "gossip"
          ? "理性吃瓜：先看原委，再判断，别急着站队"
          : "这是问答/闲聊，不需要观察报告",
        false
      );
      return;
    }
    state.pendingSession = data.session_id;
    if (data.plan && data.plan.length) view.showPlan(data.plan);
    (data.thoughts || []).forEach((t) => view.addThought(t.text));
    view.appendToken("");
    view.done();
    view.addTrace("已完成检索，等你确认证据", "ok");
    renderEvidence(data);
  }

  async function confirmGenerate() {
    if (state.streaming) return;
    const sessionId = state.pendingSession;
    if (!sessionId) return;
    const supplement = ($("evSupplement").value || "").trim();
    state.pendingSession = null;

    const view = appendAssistantMsg();
    resetReport(true);
    setStreaming(true);
    try {
      await streamConfirm(sessionId, supplement, view);
    } catch (err) {
      view.error(err && err.message ? err.message : "未知错误");
      showEmpty("生成报告失败，请重试", false);
    } finally {
      setStreaming(false);
      $("evSupplement").value = "";
      loadMemory();
    }
  }

  function cancelEvidence() {
    state.pendingSession = null;
    $("evSupplement").value = "";
    showEmpty(DEFAULT_EMPTY_TEXT, false);
  }

  async function send(topicOverride) {
    if (state.streaming) return;
    const raw = (topicOverride !== undefined ? topicOverride : input.value).trim();
    if (!raw) return;

    if (state.mode === "thinking") {
      await sendThink(topicOverride !== undefined ? topicOverride : raw);
      return;
    }

    if (state.mode === "search" || topicOverride !== undefined) {
      state.sessionId = "";
      state.hasReport = false;
    }

    let message;
    let clarifyContext = "";
    if (state.pendingTopic && topicOverride === undefined) {
      message = state.pendingTopic;
      clarifyContext = raw;
      state.pendingTopic = null;
      updateClarifyHint();
      appendUserMsg(raw);
    } else {
      message = raw;
      state.pendingTopic = null;
      updateClarifyHint();
      appendUserMsg(raw);
    }

    if (topicOverride === undefined) {
      input.value = "";
      input.style.height = "auto";
    }

    const isFreshCase = !state.sessionId;
    const view = appendAssistantMsg();
    if (isFreshCase) {
      resetReport(true);
      state.hasReport = false;
    }
    setStreaming(true);
    try {
      await streamChat(message, clarifyContext, view);
    } catch (err) {
      view.error(err && err.message ? err.message : "未知错误");
      if (isFreshCase) resetReport(false);
    } finally {
      setStreaming(false);
      loadMemory();
      if (!state.hasReport) {
        const pending = reportEmptyText.textContent;
        if (pending && !state.sessionId) showEmpty(pending, false);
      }
    }
  }

  function historyKey(userId) {
    return "lk_history_" + (userId || "guest");
  }

  function loadHistoryData(userId, migrateLegacy) {
    try {
      const raw = localStorage.getItem(historyKey(userId));
      const arr = raw ? JSON.parse(raw) : [];
      if (Array.isArray(arr) && arr.length) return arr;
      if (migrateLegacy) {
        const legacy = localStorage.getItem("lk_history");
        const old = legacy ? JSON.parse(legacy) : [];
        return Array.isArray(old) ? old : [];
      }
      return [];
    } catch (e) {
      return [];
    }
  }

  function saveHistory(report) {
    if (!report || report.no_data) return;
    const item = { id: Date.now() + Math.random(), topic: report.topic, ts: Date.now(), report: report };
    state.history = [item, ...state.history.filter((h) => h.topic !== report.topic)].slice(0, 12);
    try {
      localStorage.setItem(historyKey(state.userId), JSON.stringify(state.history));
    } catch (e) {
      state.history = state.history.slice(0, 6);
    }
  }

  async function loadMemory() {
    try {
      const res = await fetch(
        "/api/memory?user_id=" + encodeURIComponent(state.userId) + "&nickname=" + encodeURIComponent(state.nickname || "知友")
      );
      if (!res.ok) return;
      state.memory = await res.json();
      updateMemoryBadge();
    } catch (e) {
      // 记忆服务不可用时不影响聊天
    }
  }

  function updateMemoryBadge() {
    const badge = $("memoryBadge");
    if (!badge) return;
    const count = state.memory && state.memory.count ? state.memory.count : 0;
    if (count > 0) {
      badge.classList.remove("hidden");
      badge.textContent = "🧠 记得你 " + count + " 次";
      badge.title = (state.memory && state.memory.summary) || "";
    } else {
      badge.classList.add("hidden");
    }
  }

  function renderMemory() {
    const summary = $("memorySummary");
    const turnsBox = $("memoryTurns");
    if (!summary || !turnsBox) return;
    turnsBox.innerHTML = "";
    const memory = state.memory || {};
    const turns = memory.turns || [];
    summary.textContent =
      memory.count > 0
        ? "🧠 " + (memory.summary || "看山记得你聊过 " + memory.count + " 次") + "（更新于 " + (memory.updated_at || "刚刚") + "）"
        : "看山还没有关于你的记忆，聊两句就开始记住了";
    turns
      .slice()
      .reverse()
      .slice(0, 8)
      .forEach((turn) => {
        const card = document.createElement("div");
        card.className = "rounded-xl border border-violet-100 bg-violet-50/50 p-2.5";
        const user = document.createElement("p");
        user.className = "text-[11.5px] font-semibold text-slate-600";
        user.textContent = "你：" + (turn.user || "（无内容）");
        const assistant = document.createElement("p");
        assistant.className = "mt-1 line-clamp-2 text-[10.5px] leading-relaxed text-violet-500";
        assistant.textContent = "看山：" + (turn.assistant || "已记下");
        const time = document.createElement("p");
        time.className = "mt-1 text-[9.5px] text-slate-300";
        time.textContent = turn.ts ? new Date(turn.ts * 1000).toLocaleString("zh-CN") : "";
        card.appendChild(user);
        card.appendChild(assistant);
        card.appendChild(time);
        turnsBox.appendChild(card);
      });
  }

  async function clearMemory() {
    if (!confirm("确定清空看山对你的全部历史记忆吗？")) return;
    try {
      await fetch("/api/memory?user_id=" + encodeURIComponent(state.userId), { method: "DELETE" });
      state.memory = null;
      updateMemoryBadge();
      renderMemory();
    } catch (e) {
      alert("清空失败，请稍后再试");
    }
  }

  function renderHistory() {
    const list = $("historyList");
    list.innerHTML = "";
    renderMemory();
    if (!state.history.length) {
      $("historyEmpty").classList.remove("hidden");
      return;
    }
    $("historyEmpty").classList.add("hidden");
    state.history.forEach((item) => {
      const btn = document.createElement("button");
      btn.className = "w-full rounded-xl border border-slate-100 bg-slate-50 p-3 text-left transition hover:border-zhihu hover:bg-blue-50";
      const top = document.createElement("div");
      top.className = "flex items-center justify-between";
      const t = document.createElement("span");
      t.className = "text-[13px] font-semibold text-slate-700";
      t.textContent = item.topic;
      const score = document.createElement("span");
      score.className = "text-[10px] font-semibold text-slate-400";
      const em = item.report && item.report.emotion;
      score.textContent = em && em.score != null ? em.score + "%" : "";
      top.appendChild(t);
      top.appendChild(score);
      const time = document.createElement("div");
      time.className = "mt-1 text-[10px] text-slate-400";
      time.textContent = new Date(item.ts).toLocaleString("zh-CN");
      btn.appendChild(top);
      btn.appendChild(time);
      btn.addEventListener("click", () => {
        renderReport(item.report);
        closeHistory();
      });
      list.appendChild(btn);
    });
  }

  async function openHistory() {
    await loadMemory();
    renderHistory();
    $("historyModal").classList.remove("hidden");
    $("historyModal").classList.add("flex");
  }

  function closeHistory() {
    $("historyModal").classList.add("hidden");
    $("historyModal").classList.remove("flex");
  }

  function renderCapabilitySkills(skills) {
    const box = $("capSkillsPanel");
    box.innerHTML = "";
    if (!skills.length) {
      box.innerHTML = '<p class="text-[11px] text-slate-400">暂无 Skill</p>';
      return;
    }
    skills.forEach((skill) => {
      const card = document.createElement("div");
      card.className = "rounded-2xl border border-slate-100 bg-slate-50/70 p-3 transition hover:border-zhihu hover:bg-blue-50/40";
      const top = document.createElement("div");
      top.className = "flex items-center gap-2";
      const name = document.createElement("span");
      name.className = "rounded-full bg-zhihu px-2 py-0.5 text-[10px] font-bold text-white";
      name.textContent = skill.name;
      const title = document.createElement("span");
      title.className = "text-[12.5px] font-bold text-slate-700";
      title.textContent = skill.title;
      const cat = document.createElement("span");
      cat.className = "ml-auto rounded-full bg-white px-2 py-0.5 text-[9.5px] font-semibold text-slate-400";
      cat.textContent = skill.category || "通用";
      top.appendChild(name);
      top.appendChild(title);
      top.appendChild(cat);
      const desc = document.createElement("p");
      desc.className = "mt-1.5 text-[11px] leading-relaxed text-slate-500";
      desc.textContent = skill.description;
      const tags = document.createElement("div");
      tags.className = "mt-2 flex flex-wrap gap-1";
      (skill.tags || []).forEach((tag) => {
        const chip = document.createElement("span");
        chip.className = "rounded-full bg-white px-2 py-0.5 text-[9px] font-medium text-slate-400";
        chip.textContent = "#" + tag;
        tags.appendChild(chip);
      });
      card.appendChild(top);
      card.appendChild(desc);
      card.appendChild(tags);
      box.appendChild(card);
    });
  }

  function renderCapabilityMcp(tools) {
    const box = $("capMcpTools");
    box.innerHTML = "";
    tools.forEach((tool) => {
      const row = document.createElement("div");
      row.className = "rounded-xl border border-emerald-100 bg-white p-2.5";
      const name = document.createElement("p");
      name.className = "font-mono text-[11.5px] font-semibold text-emerald-700";
      name.textContent = tool.name;
      const desc = document.createElement("p");
      desc.className = "mt-1 text-[10.5px] leading-relaxed text-slate-500";
      desc.textContent = tool.description || "";
      row.appendChild(name);
      row.appendChild(desc);
      box.appendChild(row);
    });
  }

  async function loadCapabilities(force) {
    if (state.capabilities && !force) return state.capabilities;
    try {
      const res = await fetch("/api/capabilities/overview");
      if (!res.ok) return null;
      const data = await res.json();
      state.capabilities = data;
      $("capSkillCount").textContent = (data.skills || []).length;
      $("capRagCount").textContent = (data.rag || {}).documents || 0;
      $("capMcpCount").textContent = ((data.mcp || {}).tools || []).length;
      renderCapabilitySkills(data.skills || []);
      renderCapabilityMcp((data.mcp || {}).tools || []);
      return data;
    } catch (e) {
      return null;
    }
  }

  async function runRagSearch() {
    const query = ($("capRagInput").value || "").trim();
    const box = $("capRagResults");
    if (!query) {
      box.innerHTML = '<p class="rounded-xl bg-amber-50 px-3 py-3 text-[11px] text-amber-500">先输入一个检索问题</p>';
      return;
    }
    box.innerHTML = '<p class="rounded-xl bg-slate-50 px-3 py-6 text-center text-[11px] text-slate-400">检索中…</p>';
    try {
      const res = await fetch("/api/rag/search?q=" + encodeURIComponent(query) + "&top_k=5");
      const data = await res.json();
      const hits = data.hits || [];
      box.innerHTML = "";
      if (!hits.length) {
        box.innerHTML = '<p class="rounded-xl bg-slate-50 px-3 py-6 text-center text-[11px] text-slate-400">没有命中知识库内容</p>';
        return;
      }
      hits.forEach((hit) => {
        const card = document.createElement("div");
        card.className = "rounded-xl border border-violet-100 bg-violet-50/50 p-3";
        const top = document.createElement("div");
        top.className = "flex items-center gap-2";
        const title = document.createElement("span");
        title.className = "text-[12px] font-bold text-slate-700";
        title.textContent = hit.title || hit.id;
        const badge = document.createElement("span");
        badge.className = "ml-auto rounded-full bg-white px-2 py-0.5 text-[9.5px] font-semibold text-violet-400";
        badge.textContent = (hit.category || "知识") + " · " + hit.score;
        top.appendChild(title);
        top.appendChild(badge);
        const content = document.createElement("p");
        content.className = "mt-1.5 text-[10.5px] leading-relaxed text-slate-500";
        content.textContent = hit.content || "";
        card.appendChild(top);
        card.appendChild(content);
        box.appendChild(card);
      });
    } catch (e) {
      box.innerHTML = '<p class="rounded-xl bg-red-50 px-3 py-3 text-[11px] text-red-500">检索失败，请稍后再试</p>';
    }
  }

  function ragEsc(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  async function refreshRagDocs() {
    const statsEl = $("ragDocStats");
    const listEl = $("ragDocList");
    try {
      const [sres, dres] = await Promise.all([
        fetch("/api/rag/stats"),
        fetch("/api/rag/docs"),
      ]);
      if (sres.ok) {
        const s = await sres.json();
        if (statsEl) statsEl.textContent = `文档 ${s.documents || 0} · 文本块 ${s.chunks || 0}`;
        const capCount = $("capRagCount");
        if (capCount) capCount.textContent = s.documents || 0;
      }
      if (dres.ok && listEl) {
        const d = await dres.json();
        const items = d.items || [];
        if (!items.length) {
          listEl.innerHTML =
            '<p class="rounded-lg bg-white px-2 py-3 text-center text-[10.5px] text-slate-400">还没有上传文档</p>';
        } else {
          listEl.innerHTML = items
            .map((it) => (
              '<div class="flex items-center gap-2 rounded-lg bg-white px-2 py-1.5">'
              + `<span class="truncate text-[11px] font-medium text-slate-600">${ragEsc(it.title)}</span>`
              + '<span class="ml-auto shrink-0 rounded-full bg-violet-50 px-2 py-0.5 text-[9px] font-semibold text-violet-400">'
              + `${ragEsc(it.category || "文档")}</span></div>`
            ))
            .join("");
        }
      }
    } catch (e) {
      if (statsEl) statsEl.textContent = "统计获取失败";
    }
  }

  async function uploadRagFile() {
    const input = $("ragUploadInput");
    const btn = $("ragUploadBtn");
    const status = $("ragUploadStatus");
    const file = input && input.files && input.files[0];
    if (!file) {
      if (status) status.textContent = "请先选择一个 PDF / Markdown / TXT 文件";
      return;
    }
    if (btn) {
      btn.disabled = true;
      btn.textContent = "上传中…";
    }
    if (status) status.textContent = `正在解析并入库：${file.name}`;
    try {
      const fd = new FormData();
      fd.append("file", file, file.name);
      const res = await fetch("/api/rag/ingest", { method: "POST", body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || data.error || `HTTP ${res.status}`);
      if (status) status.textContent = `✅ 已入库：${file.name}（新增 ${data.added_chunks} 个文本块）`;
      input.value = "";
      await refreshRagDocs();
    } catch (e) {
      if (status) status.textContent = `❌ 上传失败：${e.message || e}`;
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "上传";
      }
    }
  }

  function switchCapTab(tab) {
    document.querySelectorAll("[data-cap-tab]").forEach((btn) => {
      const active = btn.dataset.capTab === tab;
      btn.classList.toggle("bg-white", active);
      btn.classList.toggle("shadow-sm", active);
      btn.classList.toggle("text-zhihu", active);
      btn.classList.toggle("text-slate-400", !active);
    });
    $("capSkillsPanel").classList.toggle("hidden", tab !== "skills");
    $("capRagPanel").classList.toggle("hidden", tab !== "rag");
    $("capMcpPanel").classList.toggle("hidden", tab !== "mcp");
    if (tab === "rag") refreshRagDocs();
  }

  async function openCapabilities() {
    $("capabilityModal").classList.remove("hidden");
    $("capabilityModal").classList.add("flex");
    await loadCapabilities(false);
    switchCapTab("skills");
  }

  function closeCapabilities() {
    $("capabilityModal").classList.add("hidden");
    $("capabilityModal").classList.remove("flex");
  }

  async function exportCard() {
    const btn = $("shareBtn");
    if (reportBody.classList.contains("hidden")) return;

    btn.disabled = true;
    btn.innerHTML = '<span>⏳</span> 看山正在拍照…';

    const scrollArea = reportCard.querySelector(".thin-scroll");
    const prev = {
      cardHeight: reportCard.style.height,
      cardMinHeight: reportCard.style.minHeight,
      overflow: scrollArea ? scrollArea.style.overflow : "",
      flex: scrollArea ? scrollArea.style.flex : "",
    };

    reportCard.style.height = "auto";
    reportCard.style.minHeight = "0";
    if (scrollArea) {
      scrollArea.style.overflow = "visible";
      scrollArea.style.flex = "none";
    }

    try {
      const canvas = await html2canvas(reportCard, {
        backgroundColor: "#ffffff",
        scale: 2,
        useCORS: true,
        windowWidth: reportCard.scrollWidth,
        scrollX: 0,
        scrollY: 0,
      });
      const link = document.createElement("a");
      link.download = "看山观察卡片_" + Date.now() + ".png";
      link.href = canvas.toDataURL("image/png");
      link.click();
    } catch (err) {
      alert("截图失败：" + (err && err.message ? err.message : "未知错误"));
    } finally {
      reportCard.style.height = prev.cardHeight;
      reportCard.style.minHeight = prev.cardMinHeight;
      if (scrollArea) {
        scrollArea.style.overflow = prev.overflow;
        scrollArea.style.flex = prev.flex;
      }
      btn.disabled = false;
      btn.innerHTML = '<span>🖼️</span> 生成看山观察卡片';
    }
  }

  function autoGrow(el) {
    el.style.height = "auto";
    el.style.height = Math.min(el.scrollHeight, 112) + "px";
  }

  async function bootstrapAuth() {
    const params = new URLSearchParams(window.location.search);
    const auth = params.get("auth");
    const authReason = params.get("reason") || "未知错误";
    if (auth) window.history.replaceState({}, "", window.location.pathname);

    let loaderUser = null;
    try {
      const res = await fetch("/api/auth/zhihu/me");
      if (res.ok) {
        const data = await res.json();
        if (data.logged_in && data.user_id) {
          loaderUser = data;
          state.userId = data.user_id;
          state.nickname = data.nickname || "知友";
          state.avatarUrl = data.avatar_url || "";
          state.provider = data.provider || "zhihu";
          state.history = loadHistoryData(state.userId, true);
          state.sessionId = "";
          state.hasReport = false;
          persistUser();
          renderUser();
        }
      }
    } catch (e) {
      // 未登录或后端不可用时保留本地身份
    }

    if (sakuraCtl) {
      sakuraCtl.updateAuth(loaderUser, {
        oauthEnabled: state.authConfig ? !!state.authConfig.oauth_enabled : undefined,
      });
      if (auth === "ok" && loaderUser) {
        sakuraCtl.setNotice("知乎授权成功，正在唤醒看山…");
        setTimeout(() => {
          if (sakuraCtl) sakuraCtl.enter();
        }, 1200);
      } else if (auth === "unconfigured") {
        sakuraCtl.setNotice("知乎 OAuth 尚未配置，可以先用落樱进入体验");
      } else if (auth === "error") {
        sakuraCtl.setNotice("知乎授权失败：" + authReason);
      }
    } else if (auth === "unconfigured") {
      alert("知乎 OAuth 尚未配置，已为你保留体验登录入口。");
    } else if (auth === "error") {
      alert("知乎授权失败：" + authReason + "\n可改用体验登录。");
    }
    await loadMemory();
  }

  $("modeSearch").addEventListener("click", () => setMode("search"));
  $("modeThink").addEventListener("click", () => setMode("thinking"));
  $("loginBtn").addEventListener("click", openLogin);
  $("switchUser").addEventListener("click", openLogin);
  $("zhihuOAuthBtn").addEventListener("click", startZhihuOAuth);
  $("loginConfirm").addEventListener("click", confirmLogin);
  $("loginCancel").addEventListener("click", closeLogin);
  $("loginModal").addEventListener("click", (e) => {
    if (e.target === $("loginModal")) closeLogin();
  });
  $("loginInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") confirmLogin();
  });

  $("capabilityBtn").addEventListener("click", openCapabilities);
  $("capabilityClose").addEventListener("click", closeCapabilities);
  $("capabilityModal").addEventListener("click", (e) => {
    if (e.target === $("capabilityModal")) closeCapabilities();
  });
  document.querySelectorAll("[data-cap-tab]").forEach((btn) => {
    btn.addEventListener("click", () => switchCapTab(btn.dataset.capTab));
  });
  $("capRagSearchBtn").addEventListener("click", runRagSearch);
  $("capRagInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") runRagSearch();
  });
  $("ragUploadBtn").addEventListener("click", uploadRagFile);
  $("ragDocsRefresh").addEventListener("click", refreshRagDocs);

  $("historyBtn").addEventListener("click", openHistory);
  $("historyClose").addEventListener("click", closeHistory);
  $("clearMemory").addEventListener("click", clearMemory);
  $("historyModal").addEventListener("click", (e) => {
    if (e.target === $("historyModal")) closeHistory();
  });

  $("stanceGroup").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-stance]");
    if (!btn) return;
    state.userStance = btn.dataset.stance;
    updateStanceUI();
  });

  $("copyReplyBtn").addEventListener("click", async () => {
    const text = $("replyText").textContent || "";
    try {
      await navigator.clipboard.writeText(text);
      const btn = $("copyReplyBtn");
      btn.textContent = "已复制";
      setTimeout(() => (btn.textContent = "复制"), 1500);
    } catch (e) {
      alert("复制失败，请手动选择文本复制");
    }
  });

  $("evConfirm").addEventListener("click", confirmGenerate);
  $("evCancel").addEventListener("click", cancelEvidence);
  $("svClose").addEventListener("click", closeSourceViewer);
  const wsRefreshBtn = $("wsRefresh");
  if (wsRefreshBtn) wsRefreshBtn.addEventListener("click", loadWorkspaceTree);

  sendBtn.addEventListener("click", () => send());
  input.addEventListener("input", () => autoGrow(input));
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  });

  $("topicChips").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-topic]");
    if (!btn || btn.disabled) return;
    state.hotSummary = btn.dataset.summary || "";
    send(btn.dataset.topic);
  });

  $("shareBtn").addEventListener("click", exportCard);

  $("hotRefresh").addEventListener("click", loadHotTopics);

  sakuraCtl = initSakuraLoader();
  loadAuthConfig();
  updateModeUI();
  renderUser();
  updateStanceUI();
  updateClarifyHint();
  renderTopicChips(DEFAULT_TOPICS);
  loadHotTopics();
  setInterval(loadHotTopics, 60000);
  resetReport(false);
  bootstrapAuth();
})();