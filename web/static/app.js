/* ComfyParty Web Frontend — Relative-path SPA with SSE live updates, presets & queueing */
(function () {
  const state = {
    boot: null,
    workers: [],
    recipes: [],
    selectedRecipeId: '',
    selectedWorkerId: 'auto',
    selectedPresetId: '',
    selectedModel: '',
    selectedLang: 'zh',
    variantsCount: 1,
    expandedVariants: [],
    activeVariantIdx: 0,
    loras: [],
    maxLoras: 4,
    activeJobId: null,
    activeJobTimer: null,
    galleryScope: 'all',
    galleryItems: [],
    favorites: [],
    latestKey: '',
    latestKeyLabel: '我的显卡节点',
    lightboxItem: null,
  };

  const $ = (id) => document.getElementById(id);

  function toast(msg, ms = 2600) {
    const el = $('toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove('show'), ms);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: opts.body ? { 'Content-Type': 'application/json', ...(opts.headers || {}) } : (opts.headers || {}),
      ...opts,
    });
    const text = await res.text();
    let data = {};
    try { data = JSON.parse(text); } catch { data = { error: text || `HTTP ${res.status}` }; }
    if (res.status === 401 && data.login_url) {
      toast('登录态已失效，正在跳转登录…');
      setTimeout(() => { location.href = data.login_url; }, 900);
      throw new Error(data.message || '请先登录');
    }
    if (!res.ok) throw new Error(data.error || data.message || `请求失败 (${res.status})`);
    return data;
  }

  function escHtml(s) {
    return String(s || '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function shortModelLabel(name) {
    return String(name || '').replace(/^.*[\\/]/, '').replace(/\.(safetensors|ckpt|pt|gguf)$/i, '');
  }

  function getHubBaseUrl() {
    let url = window.location.origin + window.location.pathname;
    if (url.endsWith('/index.html')) url = url.slice(0, -'/index.html'.length);
    return url.replace(/\/+$/, '');
  }

  // ==================== Navigation & Dialogs ====================
  const VIEW_TITLES = {
    studio: '生图工坊',
    nodes: '算力节点',
    gallery: '共享画廊',
    favorites: '提示词库',
    contribute: '贡献算力',
  };

  function switchView(name) {
    document.querySelectorAll('#mainNav .nav-item').forEach((b) => b.classList.toggle('active', b.dataset.view === name));
    document.querySelectorAll('.view-panel').forEach((p) => p.classList.toggle('active', p.id === `view-${name}`));
    $('pageTitle').textContent = VIEW_TITLES[name] || 'ComfyParty';
    if (name === 'nodes') renderNodesView();
    if (name === 'gallery') loadGallery();
    if (name === 'favorites') loadFavorites();
    if (name === 'contribute') loadWorkerKeys();
  }

  document.querySelectorAll('#mainNav .nav-item').forEach((b) => {
    b.addEventListener('click', () => switchView(b.dataset.view));
  });

  $('themeBtn').addEventListener('click', () => window.AgyTheme.cycle());
  $('helpBtn').addEventListener('click', () => $('helpDialog').showModal());
  $('goContributeBtn').addEventListener('click', () => switchView('contribute'));

  document.querySelectorAll('[data-close]').forEach((btn) => {
    btn.addEventListener('click', () => $(btn.dataset.close).close());
  });
  ['helpDialog', 'lightboxDialog'].forEach((id) => {
    $(id).addEventListener('click', (e) => { if (e.target === $(id)) $(id).close(); });
  });

  // ==================== Recipes, Presets & Workers Sync ====================
  function computeOnlineRecipeCounts() {
    const counts = {};
    state.workers.forEach((w) => {
      if (w.state === 'paused') return;
      (w.recipes || []).forEach((r) => {
        counts[r.recipe_id] = (counts[r.recipe_id] || 0) + 1;
      });
    });
    return counts;
  }

  function getRecipe(id) {
    return state.recipes.find((r) => r.id === id) || state.recipes[0];
  }

  function getCompatibleWorkers(recipeId) {
    return state.workers.filter((w) => (w.recipes || []).some((r) => r.recipe_id === recipeId));
  }

  function getTargetWorkerMatch() {
    const compat = getCompatibleWorkers(state.selectedRecipeId);
    if (!compat.length) return { worker: null, match: null };
    let w = state.selectedWorkerId !== 'auto'
      ? compat.find((x) => x.worker_id === state.selectedWorkerId)
      : compat.filter((x) => x.state !== 'paused').sort((a, b) => {
          const rank = (s) => (s === 'idle' ? 0 : s === 'busy_job' ? 1 : 2);
          return rank(a.state) - rank(b.state) || a.queue_depth - b.queue_depth;
        })[0];
    if (!w) w = compat[0];
    const match = (w.recipes || []).find((r) => r.recipe_id === state.selectedRecipeId) || null;
    return { worker: w, match };
  }

  function updateHeaderAndSidebar() {
    const online = state.workers.length;
    const activeOnline = state.workers.filter((w) => w.state !== 'paused').length;
    const idleCount = state.workers.filter((w) => w.state === 'idle').length;
    const rCounts = computeOnlineRecipeCounts();
    const readyRecipes = Object.keys(rCounts).length;

    $('sideOnlineCount').textContent = `${online} 台`;
    $('sideRecipeCount').textContent = `${readyRecipes} 套`;

    const chip = $('topOnlineChip');
    if (online === 0) {
      chip.className = 'chip bad';
      $('topOnlineText').textContent = '暂无在线算力节点';
    } else if (idleCount > 0) {
      chip.className = 'chip good';
      $('topOnlineText').textContent = `${online} 台显卡在线 · ${idleCount} 空闲`;
    } else if (activeOnline > 0) {
      chip.className = 'chip warn';
      $('topOnlineText').textContent = `${online} 台在线 · 繁忙可排队`;
    } else {
      chip.className = 'chip bad';
      $('topOnlineText').textContent = `${online} 台在线 · 均已暂停`;
    }
  }

  function renderRecipePills() {
    const counts = computeOnlineRecipeCounts();
    const box = $('recipePills');
    box.innerHTML = '';
    state.recipes.forEach((rec) => {
      const cnt = counts[rec.id] || 0;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'recipe-pill' + (state.selectedRecipeId === rec.id ? ' active' : '') + (cnt === 0 ? ' offline' : '');
      btn.innerHTML = `<span>${escHtml(rec.name)}</span><span class="cnt">${cnt}</span>`;
      btn.title = rec.description || '';
      btn.addEventListener('click', () => selectRecipe(rec.id, true));
      box.appendChild(btn);
    });
  }

  function applyPreset(preset, updateParams = true) {
    if (!preset) {
      state.selectedPresetId = '';
      state.loras = [];
      renderLoraRows();
      return;
    }
    state.selectedPresetId = preset.id;
    state.loras = (preset.loras || []).map((x) => ({ name: x.name, strength: Number(x.strength) }));
    if (updateParams) {
      if (preset.steps) $('stepsInput').value = preset.steps;
      if (preset.cfg) $('cfgInput').value = preset.cfg;
      if (preset.style && [...$('styleSelect').options].some((o) => o.value === preset.style)) {
        $('styleSelect').value = preset.style;
      }
    }
    renderLoraRows();
  }

  function selectRecipe(recipeId, applyDefaults = false) {
    state.selectedRecipeId = recipeId;
    state.selectedPresetId = '';
    const rec = getRecipe(recipeId);
    renderRecipePills();
    renderWorkerAndModelSelectors(applyDefaults);

    if (applyDefaults && rec) {
      $('negInput').value = rec.default_negative || '';
      const sz = `${rec.default_width}x${rec.default_height}`;
      const sizeSel = $('sizeSelect');
      if ([...sizeSel.options].some((o) => o.value === sz)) sizeSel.value = sz;
      setLang(rec.default_lang || 'zh');
    }
  }

  function renderWorkerAndModelSelectors(applyPresetDefaults = false) {
    const compat = getCompatibleWorkers(state.selectedRecipeId);
    const wSel = $('workerSelect');
    const prevW = state.selectedWorkerId;
    const queueableCount = compat.filter((x) => x.state !== 'paused').length;
    wSel.innerHTML = `<option value="auto">⚡ 自动分配 / 忙时自动排队（${queueableCount} 台可用）</option>`;
    compat.forEach((w) => {
      const stLabel =
        w.state === 'idle' ? '空闲'
        : w.state === 'busy_job' ? `渲染中 · 排队 ${w.queue_depth}`
        : w.state === 'busy_owner' ? `主人用卡 · 可排队(${w.queue_depth})`
        : '已暂停';
      const oll = w.ollama_ok ? ' · 带扩写' : '';
      const opt = document.createElement('option');
      opt.value = w.worker_id;
      opt.textContent = `${w.name} (${w.gpu_name} · ${stLabel}${oll})`;
      wSel.appendChild(opt);
    });
    if (prevW !== 'auto' && compat.some((x) => x.worker_id === prevW)) {
      wSel.value = prevW;
    } else {
      state.selectedWorkerId = 'auto';
      wSel.value = 'auto';
    }

    const { worker, match } = getTargetWorkerMatch();
    state.maxLoras = worker ? (worker.max_loras || 4) : 4;

    // Presets dropdown
    const pSel = $('presetSelect');
    const presets = (match && match.presets) ? match.presets : [];
    pSel.innerHTML = '';
    if (presets.length) {
      presets.forEach((p) => {
        const opt = document.createElement('option');
        opt.value = p.id;
        const lcnt = (p.loras || []).length;
        opt.textContent = lcnt > 0 ? `${p.name} · ${lcnt} LoRA` : `${p.name} · 纯底模`;
        pSel.appendChild(opt);
      });
      const existing = presets.find((p) => p.id === state.selectedPresetId);
      if (existing && !applyPresetDefaults) {
        pSel.value = existing.id;
      } else {
        pSel.value = presets[0].id;
        applyPreset(presets[0], true);
      }
    } else {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '默认标准参数';
      pSel.appendChild(opt);
      if (applyPresetDefaults) applyPreset(null, false);
    }

    // Model variants dropdown
    const mSel = $('modelSelect');
    const prevM = state.selectedModel;
    mSel.innerHTML = '';
    if (match && match.models && match.models.length) {
      match.models.forEach((m) => {
        const opt = document.createElement('option');
        opt.value = m;
        opt.textContent = shortModelLabel(m);
        opt.title = m;
        mSel.appendChild(opt);
      });
      if (prevM && match.models.includes(prevM)) {
        mSel.value = prevM;
      } else {
        state.selectedModel = match.default_model || match.models[0];
        mSel.value = state.selectedModel;
      }
    } else {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = '暂无支持该配方的在线节点';
      mSel.appendChild(opt);
      state.selectedModel = '';
    }

    // Node status & submit button copy
    const canQueue = Boolean(worker && worker.state !== 'paused');
    const willQueue = Boolean(worker && (worker.state === 'busy_job' || worker.state === 'busy_owner' || worker.queue_depth > 0));
    $('selectedNodeBadge').textContent = worker
      ? (state.selectedWorkerId === 'auto' ? `自动 → ${worker.name}` : `指定：${worker.name}`) + ` · ≤${state.maxLoras} LoRA`
      : '无匹配节点';

    const genBtn = $('generateBtn');
    if (!state.activeJobId) {
      genBtn.disabled = !canQueue;
      genBtn.textContent = !canQueue
        ? '暂无可用节点'
        : willQueue
          ? `⏳ 加入队列排队出图（当前 ${worker.queue_depth} 单）`
          : '🎨 提交算力出图';
    }

    // Co-located Ollama status
    const ollamaNode = worker && worker.ollama_ok && worker.state !== 'paused'
      ? worker
      : (state.selectedWorkerId === 'auto' ? state.workers.find((w) => w.ollama_ok && w.state !== 'paused') : null);

    const ob = $('ollamaBadge');
    if (ollamaNode) {
      ob.className = 'chip good';
      ob.innerHTML = `<i class="sdot"></i><span>${escHtml(ollamaNode.name)} · ${escHtml(ollamaNode.ollama_models[0].name)}</span>`;
      $('expandBtn').disabled = false;
      $('translateBtn').disabled = false;
    } else {
      ob.className = 'chip warn';
      ob.innerHTML = `<i class="sdot"></i><span>当前节点未开 Ollama</span>`;
      $('expandBtn').disabled = true;
      $('translateBtn').disabled = true;
    }

    renderLoraRows();
  }

  $('workerSelect').addEventListener('change', (e) => {
    state.selectedWorkerId = e.target.value;
    renderWorkerAndModelSelectors(true);
  });
  $('presetSelect').addEventListener('change', (e) => {
    const { match } = getTargetWorkerMatch();
    const p = (match?.presets || []).find((x) => x.id === e.target.value);
    applyPreset(p || null, true);
  });
  $('modelSelect').addEventListener('change', (e) => {
    state.selectedModel = e.target.value;
  });

  // ==================== Language & Variants ====================
  function setLang(lang) {
    state.selectedLang = lang === 'en' ? 'en' : 'zh';
    document.querySelectorAll('#langSeg button').forEach((b) => b.classList.toggle('active', b.dataset.lang === state.selectedLang));
  }
  document.querySelectorAll('#langSeg button').forEach((b) => {
    b.addEventListener('click', () => setLang(b.dataset.lang));
  });
  document.querySelectorAll('#varSeg button').forEach((b) => {
    b.addEventListener('click', () => {
      state.variantsCount = Number(b.dataset.var) || 1;
      document.querySelectorAll('#varSeg button').forEach((x) => x.classList.toggle('active', x === b));
    });
  });

  document.querySelectorAll('.idea-pill').forEach((b) => {
    b.addEventListener('click', () => { $('ideaInput').value = b.dataset.idea || ''; });
  });

  function showVariant(idx) {
    const v = state.expandedVariants[idx];
    if (!v) return;
    state.activeVariantIdx = idx;
    $('promptInput').value = v.text || '';
    if (v.zh_preview) {
      $('backTrBox').style.display = 'block';
      $('backTrBox').textContent = `中文直译核对：${v.zh_preview}`;
    } else {
      $('backTrBox').style.display = 'none';
    }
    document.querySelectorAll('#variantTabs button').forEach((b, i) => b.classList.toggle('active', i === idx));
  }

  $('expandBtn').addEventListener('click', async () => {
    const idea = $('ideaInput').value.trim();
    if (!idea) return toast('请先输入简短中文想法');
    const btn = $('expandBtn');
    const orig = btn.textContent;
    btn.disabled = true;
    btn.textContent = '⏳ 节点本地扩写中（忙时自动等待）…';
    try {
      const d = await api('./api/expand', {
        method: 'POST',
        body: JSON.stringify({
          idea,
          recipe_id: state.selectedRecipeId,
          worker_id: state.selectedWorkerId,
          style: $('styleSelect').value,
          lang: state.selectedLang,
          variants: state.variantsCount,
        }),
      });
      state.expandedVariants = d.variants || [];
      if (state.expandedVariants.length) {
        $('variantBar').style.display = 'flex';
        $('expandElapsed').textContent = `${d.worker_name} · ${d.elapsed_sec}s`;
        const tabs = $('variantTabs');
        tabs.innerHTML = '';
        state.expandedVariants.forEach((_, i) => {
          const tb = document.createElement('button');
          tb.type = 'button';
          tb.textContent = `方案 ${i + 1}`;
          tb.addEventListener('click', () => showVariant(i));
          tabs.appendChild(tb);
        });
        showVariant(0);
        toast(`扩写完成（${d.worker_name} · ${d.elapsed_sec}s，显存已清空）`);
      }
    } catch (err) {
      toast(err.message, 3600);
    } finally {
      btn.disabled = false;
      btn.textContent = orig;
    }
  });

  $('translateBtn').addEventListener('click', async () => {
    const text = $('promptInput').value.trim();
    if (!text) return toast('提示词为空');
    const btn = $('translateBtn');
    btn.disabled = true;
    try {
      const d = await api('./api/translate', {
        method: 'POST',
        body: JSON.stringify({ text, target: 'zh', worker_id: state.selectedWorkerId }),
      });
      $('backTrBox').style.display = 'block';
      $('backTrBox').textContent = `中文直译核对（${d.worker_name}）：${d.text}`;
    } catch (err) {
      toast(err.message, 3400);
    } finally {
      btn.disabled = false;
    }
  });

  // ==================== VRAM-Capped LoRAs ====================
  function renderLoraRows() {
    const { match } = getTargetWorkerMatch();
    const avail = (match && match.loras) ? match.loras : [];
    const cap = state.maxLoras || 4;
    if (state.loras.length > cap) state.loras = state.loras.slice(0, cap);

    $('advFoldTitle').textContent = `高级选项（负向提示词 · 已绑 ${state.loras.length}/${cap} 个 LoRA）`;
    $('loraLimitLabel').textContent = `已绑定 LoRA（当前显卡显存安全上限：${cap} 个）`;

    const box = $('loraContainer');
    box.innerHTML = '';
    if (!state.loras.length) {
      box.innerHTML = `<div style="font-size:12px;color:var(--faint);padding:6px 2px">当前为纯净底模直出（0 个额外 LoRA）</div>`;
      return;
    }
    state.loras.forEach((item, idx) => {
      const row = document.createElement('div');
      row.className = 'lora-row';
      const optsList = avail.includes(item.name) ? avail : [item.name, ...avail];
      const opts = optsList.map((n) => `<option value="${escHtml(n)}" title="${escHtml(n)}" ${n === item.name ? 'selected' : ''}>${escHtml(shortModelLabel(n))}</option>`).join('');
      row.innerHTML = `
        <select>${opts}</select>
        <input type="range" min="0" max="1.5" step="0.05" value="${item.strength}">
        <span class="mono" style="font-size:11px;text-align:right">${Number(item.strength).toFixed(2)}</span>
        <button type="button" class="btn sm icon-btn" style="width:28px;height:28px;min-height:28px">✕</button>
      `;
      row.querySelector('select').addEventListener('change', (e) => { item.name = e.target.value; });
      const rng = row.querySelector('input[type="range"]');
      const lbl = row.querySelector('span');
      rng.addEventListener('input', (e) => { item.strength = Number(e.target.value); lbl.textContent = item.strength.toFixed(2); });
      row.querySelector('button').addEventListener('click', () => { state.loras.splice(idx, 1); renderLoraRows(); });
      box.appendChild(row);
    });
  }

  $('addLoraBtn').addEventListener('click', () => {
    const cap = state.maxLoras || 4;
    if (state.loras.length >= cap) return toast(`当前显卡安全上限为 ${cap} 个 LoRA，防止爆显存`);
    const { match } = getTargetWorkerMatch();
    const avail = (match && match.loras) ? match.loras : [];
    const next = avail.find((x) => !state.loras.some((l) => l.name === x));
    if (!next) return toast('没有更多可添加的匹配 LoRA');
    state.loras.push({ name: next, strength: 0.65 });
    renderLoraRows();
  });

  $('clearLoraBtn').addEventListener('click', () => {
    state.loras = [];
    renderLoraRows();
  });

  // ==================== Prompt Utility Buttons ====================
  $('copyPromptBtn').addEventListener('click', async () => {
    const t = $('promptInput').value.trim();
    if (!t) return toast('提示词为空');
    try { await navigator.clipboard.writeText(t); toast('已复制提示词'); } catch { toast('复制失败，请手动全选'); }
  });

  $('randSeedBtn').addEventListener('click', () => {
    $('seedInput').value = Math.floor(Math.random() * 1999999999) + 1;
  });

  $('saveFavBtn').addEventListener('click', async () => {
    const prompt = $('promptInput').value.trim();
    if (!prompt) return toast('先写好或扩写提示词再收藏');
    const title = window.prompt('给这套提示词起个标题：', $('ideaInput').value.trim().slice(0, 22) || '精选提示词');
    if (!title) return;
    try {
      await api('./api/favorites', {
        method: 'POST',
        body: JSON.stringify({
          title,
          recipe_id: state.selectedRecipeId,
          style: $('styleSelect').value,
          idea: $('ideaInput').value.trim(),
          prompt,
        }),
      });
      toast('已收藏到提示词库');
    } catch (err) { toast(err.message); }
  });

  // ==================== Job Submission, Queueing & Cancel ====================
  function finishJobPolling() {
    clearInterval(state.activeJobTimer);
    state.activeJobTimer = null;
    state.activeJobId = null;
    $('cancelJobBtn').style.display = 'none';
    renderWorkerAndModelSelectors(false);
  }

  function renderJobState(job) {
    if (!job || (state.activeJobId && job.job_id !== state.activeJobId)) return;
    const chip = $('jobStateChip');
    const meter = $('jobMeter');
    const bar = $('jobMeterBar');
    $('jobStageText').textContent = `${job.worker_name} · ${job.stage || job.state}${job.elapsed_sec ? ` (${job.elapsed_sec}s)` : ''}`;

    if (job.state === 'queued') {
      $('cancelJobBtn').style.display = 'inline-flex';
      $('cancelJobBtn').textContent = '✕ 取消排队';
      chip.className = 'chip warn';
      chip.textContent = job.queue_position > 0 ? `排队 · 前方 ${job.queue_position} 单` : '排队首位';
      meter.classList.add('indeterminate');
    } else if (job.state === 'running') {
      $('cancelJobBtn').style.display = 'inline-flex';
      $('cancelJobBtn').textContent = '✕ 中止任务';
      chip.className = 'chip accent';
      chip.textContent = job.max_steps ? `${job.step}/${job.max_steps} 步` : '出图中';
      if (job.percent > 0) {
        meter.classList.remove('indeterminate');
        bar.style.width = `${job.percent}%`;
      } else {
        meter.classList.add('indeterminate');
      }
    } else if (job.state === 'done') {
      finishJobPolling();
      chip.className = 'chip good';
      chip.textContent = `完成 · ${job.elapsed_sec}s`;
      meter.classList.remove('indeterminate');
      bar.style.width = '100%';

      const img = (job.images || [])[0];
      if (img) {
        $('previewStage').innerHTML = `<img src="${escHtml(img.url)}" alt="result" id="liveResultImg">`;
        $('liveResultImg').addEventListener('click', () => openLightbox({
          url: img.url,
          filename: img.filename,
          worker_name: job.worker_name,
          recipe_name: job.recipe_name,
          model_name: job.model_name,
          prompt: job.meta.prompt,
          width: job.meta.width,
          height: job.meta.height,
          steps: job.meta.steps,
          seed: job.meta.seed,
          elapsed_sec: job.elapsed_sec,
          can_delete: true,
        }));
        $('previewMeta').style.display = 'flex';
        const lcnt = (job.meta.loras || []).length;
        $('previewInfoText').textContent = `${job.worker_name} · ${job.recipe_name}${lcnt ? ` (${lcnt} LoRA)` : ''} · ${job.meta.width}×${job.meta.height} · seed ${job.meta.seed}`;
        $('downloadBtn').href = img.url;
        $('downloadBtn').download = img.filename;
      }
    } else if (job.state === 'cancelled') {
      finishJobPolling();
      chip.className = 'chip';
      chip.textContent = '已取消';
      meter.classList.remove('indeterminate');
      bar.style.width = '0%';
      $('jobStageText').textContent = '已取消排队任务';
    } else if (job.state === 'error') {
      finishJobPolling();
      chip.className = 'chip bad';
      chip.textContent = '失败';
      meter.classList.remove('indeterminate');
      bar.style.width = '0%';
      $('jobStageText').textContent = job.error || '出图失败';
      toast(job.error || '出图失败', 4000);
    }
  }

  $('cancelJobBtn').addEventListener('click', async () => {
    if (!state.activeJobId) return;
    try {
      const d = await api(`./api/jobs/${encodeURIComponent(state.activeJobId)}/cancel`, { method: 'POST' });
      renderJobState(d.job);
      toast('已取消任务');
    } catch (err) { toast(err.message); }
  });

  async function submitGenerate(forceRandomSeed = false) {
    const prompt = $('promptInput').value.trim();
    if (!prompt) return toast('请先填写或扩写提示词');
    const [wStr, hStr] = ($('sizeSelect').value || '1024x1536').split('x');
    const seed = forceRandomSeed ? 0 : (Number($('seedInput').value) || 0);

    $('generateBtn').disabled = true;
    $('jobMeter').classList.add('indeterminate');
    $('jobStateChip').className = 'chip accent';
    $('jobStateChip').textContent = '派单中';
    $('jobStageText').textContent = '正在提交任务到算力调度队列…';

    try {
      const d = await api('./api/generate', {
        method: 'POST',
        body: JSON.stringify({
          recipe_id: state.selectedRecipeId,
          preset_id: state.selectedPresetId,
          worker_id: state.selectedWorkerId,
          model_name: state.selectedModel,
          prompt,
          negative: $('negInput').value.trim(),
          width: Number(wStr) || 1024,
          height: Number(hStr) || 1536,
          steps: Number($('stepsInput').value) || 12,
          cfg: Number($('cfgInput').value) || 1.0,
          seed,
          loras: state.loras.filter((x) => x.name),
          is_public: $('publicToggle').checked,
        }),
      });
      state.activeJobId = d.job.job_id;
      renderJobState(d.job);
      clearInterval(state.activeJobTimer);
      state.activeJobTimer = setInterval(async () => {
        if (!state.activeJobId) return;
        try {
          const j = await api(`./api/jobs/${encodeURIComponent(state.activeJobId)}`);
          renderJobState(j);
        } catch {}
      }, 2200);
    } catch (err) {
      finishJobPolling();
      $('jobMeter').classList.remove('indeterminate');
      $('jobStateChip').className = 'chip bad';
      $('jobStateChip').textContent = '提交失败';
      $('jobStageText').textContent = err.message;
      toast(err.message, 3600);
    }
  }

  $('generateBtn').addEventListener('click', () => submitGenerate(false));
  $('rerollBtn').addEventListener('click', () => submitGenerate(true));

  // ==================== View 2: Nodes ====================
  function renderNodesView() {
    const grid = $('nodesGrid');
    if (!state.workers.length) {
      grid.innerHTML = `<div class="card glass" style="grid-column:1/-1;text-align:center;padding:34px;color:var(--faint)">当前还没有在线显卡节点，点击「接入我的显卡」30 秒即可挂上你的闲置 GPU。</div>`;
      return;
    }
    grid.innerHTML = '';
    state.workers.forEach((w) => {
      const stMap = {
        idle: ['good', '空闲接单'],
        busy_job: ['accent', '正在出图（可排队）'],
        busy_owner: ['warn', '主人用卡（可排队）'],
        paused: ['bad', '已暂停接单'],
      };
      const [cls, txt] = stMap[w.state] || ['', w.state];
      const card = document.createElement('div');
      card.className = 'card glass node-card';
      const recipesHtml = (w.recipes || []).map((r) => `<span class="tag-mini accent">${escHtml(r.name)} (${r.models.length})</span>`).join('');
      const ollHtml = w.ollama_ok
        ? `<span class="tag-mini">🦙 Ollama: ${escHtml(w.ollama_models[0].name)}</span>`
        : `<span class="tag-mini">仅生图</span>`;
      const ctrlHtml = w.can_control
        ? `<button class="btn sm" data-ctl="${w.state === 'paused' ? 'resume' : 'pause'}">${w.state === 'paused' ? '▶ 恢复接单' : '⏸ 暂停接单'}</button>`
        : '';

      card.innerHTML = `
        <div class="card-head" style="margin-bottom:0">
          <div>
            <div class="card-title">${escHtml(w.name)}</div>
            <div style="font-size:11px;color:var(--faint)">贡献者：${escHtml(w.owner_name)}${w.state_reason ? ` · ${escHtml(w.state_reason)}` : ''}</div>
          </div>
          <span class="chip ${cls}"><i class="sdot"></i>${txt}</span>
        </div>
        <div class="node-specs">
          <div class="spec-box"><div class="k">显卡 / LoRA上限</div><div class="v" title="${escHtml(w.gpu_name)}">${escHtml(w.gpu_name)} · ≤${w.max_loras || 4}</div></div>
          <div class="spec-box"><div class="k">剩余显存</div><div class="v mono">${w.vram_free_gb} / ${w.vram_total_gb}G</div></div>
          <div class="spec-box"><div class="k">当前排队 / 累计</div><div class="v mono">${w.queue_depth}/${w.max_queue || 12} 队 · ${w.jobs_completed} 张</div></div>
        </div>
        <div class="tag-wrap">${recipesHtml}${ollHtml}</div>
        <div class="actions-row" style="justify-content:flex-end;margin-top:auto">
          <button class="btn sm primary" data-pick="${escHtml(w.worker_id)}">用这张卡画图</button>
          ${ctrlHtml}
        </div>
      `;

      card.querySelector('[data-pick]').addEventListener('click', () => {
        state.selectedWorkerId = w.worker_id;
        if ((w.recipes || []).length && !(w.recipes || []).some((r) => r.recipe_id === state.selectedRecipeId)) {
          selectRecipe(w.recipes[0].recipe_id, true);
        } else {
          renderWorkerAndModelSelectors(true);
        }
        switchView('studio');
        toast(`已指定节点：${w.name}`);
      });

      const ctlBtn = card.querySelector('[data-ctl]');
      if (ctlBtn) {
        ctlBtn.addEventListener('click', async () => {
          try {
            await api(`./api/nodes/${encodeURIComponent(w.worker_id)}/control`, {
              method: 'POST',
              body: JSON.stringify({ action: ctlBtn.dataset.ctl }),
            });
            toast(ctlBtn.dataset.ctl === 'pause' ? '已暂停接单' : '已恢复接单');
            await refreshNodes();
          } catch (err) { toast(err.message); }
        });
      }
      grid.appendChild(card);
    });
  }

  async function refreshNodes() {
    try {
      const d = await api('./api/nodes');
      state.workers = d.workers || [];
      updateHeaderAndSidebar();
      renderRecipePills();
      renderWorkerAndModelSelectors(false);
      renderNodesView();
    } catch {}
  }
  $('refreshNodesBtn').addEventListener('click', refreshNodes);

  // ==================== View 3: Gallery & Lightbox ====================
  document.querySelectorAll('#galleryScopeSeg button').forEach((b) => {
    b.addEventListener('click', () => {
      state.galleryScope = b.dataset.scope;
      document.querySelectorAll('#galleryScopeSeg button').forEach((x) => x.classList.toggle('active', x === b));
      loadGallery();
    });
  });
  $('refreshGalleryBtn').addEventListener('click', loadGallery);

  async function loadGallery() {
    try {
      const d = await api(`./api/gallery?scope=${encodeURIComponent(state.galleryScope)}`);
      state.galleryItems = d.items || [];
      if (d.storage) {
        $('galleryStorageChip').textContent = `缓存 ${d.storage.used_mb} MB / ${d.storage.max_gb} GB · ${d.storage.ttl_hours}h 清理`;
        $('sideStorage').textContent = `${d.storage.used_mb} MB`;
      }
      const grid = $('galleryGrid');
      if (!state.galleryItems.length) {
        grid.innerHTML = `<div class="card glass" style="grid-column:1/-1;text-align:center;padding:34px;color:var(--faint)">画廊暂时空空如也，去生图工坊画第一张吧。</div>`;
        return;
      }
      grid.innerHTML = '';
      state.galleryItems.forEach((item) => {
        const el = document.createElement('div');
        el.className = 'g-item glass';
        el.innerHTML = `
          <div class="g-thumb"><img src="${escHtml(item.url)}" loading="lazy" alt=""></div>
          <div class="g-foot">
            <span class="g-name" title="${escHtml(item.recipe_name)}">${escHtml(item.recipe_name)}</span>
            <span class="mono">${escHtml(item.worker_name)}</span>
          </div>
        `;
        el.addEventListener('click', () => openLightbox(item));
        grid.appendChild(el);
      });
    } catch (err) { toast(err.message); }
  }

  function openLightbox(item) {
    state.lightboxItem = item;
    $('lbTitle').textContent = `${item.recipe_name || ''} · ${item.worker_name || ''}`;
    $('lbImg').src = item.url;
    $('lbPrompt').value = item.prompt || '';
    $('lbDownloadBtn').href = item.url;
    $('lbDownloadBtn').download = item.filename || 'comfyparty.png';
    $('lbTags').innerHTML = [
      item.username ? `画师：${item.username}` : '',
      item.worker_name ? `算力：${item.worker_name}` : '',
      item.model_name ? `底模：${item.model_name}` : '',
      item.width ? `${item.width}×${item.height}` : '',
      item.steps ? `${item.steps} 步` : '',
      item.seed ? `seed ${item.seed}` : '',
      item.elapsed_sec ? `${item.elapsed_sec}s` : '',
    ].filter(Boolean).map((t) => `<span class="tag-mini">${escHtml(t)}</span>`).join('');

    $('lbDeleteBtn').style.display = item.can_delete ? 'inline-flex' : 'none';
    $('lightboxDialog').showModal();
  }

  $('lbReuseBtn').addEventListener('click', () => {
    const it = state.lightboxItem;
    if (!it) return;
    $('promptInput').value = it.prompt || '';
    if (it.recipe_id) selectRecipe(it.recipe_id, false);
    if (it.seed) $('seedInput').value = it.seed;
    $('lightboxDialog').close();
    switchView('studio');
    toast('已载入提示词到工坊');
  });

  $('lbDeleteBtn').addEventListener('click', async () => {
    const it = state.lightboxItem;
    if (!it || !it.filename) return;
    if (!confirm('确认删除这张图片？')) return;
    try {
      await api(`./api/gallery/${encodeURIComponent(it.filename)}`, { method: 'DELETE' });
      $('lightboxDialog').close();
      toast('已删除');
      loadGallery();
    } catch (err) { toast(err.message); }
  });

  // ==================== View 4: Favorites ====================
  async function loadFavorites() {
    try {
      const d = await api('./api/favorites');
      state.favorites = d.items || [];
      const box = $('favList');
      box.innerHTML = '';
      state.favorites.forEach((f) => {
        const card = document.createElement('div');
        card.className = 'card glass fav-card';
        const canDel = f.user_id !== 'system';
        card.innerHTML = `
          <div class="card-head" style="margin-bottom:0">
            <div class="card-title">${escHtml(f.title)}</div>
            <span class="chip">${escHtml(f.style || f.recipe_id || '通用')}</span>
          </div>
          <div class="fav-prompt">${escHtml(f.prompt)}</div>
          <div class="actions-row" style="margin-top:auto">
            <button class="btn sm primary grow" data-use="1">载入工坊</button>
            ${canDel ? `<button class="btn sm danger" data-del="1">删除</button>` : ''}
          </div>
        `;
        card.querySelector('[data-use]').addEventListener('click', () => {
          if (f.recipe_id) selectRecipe(f.recipe_id, true);
          $('ideaInput').value = f.idea || '';
          $('promptInput').value = f.prompt || '';
          switchView('studio');
          toast(`已载入：${f.title}`);
        });
        const del = card.querySelector('[data-del]');
        if (del) {
          del.addEventListener('click', async () => {
            await api(`./api/favorites/${encodeURIComponent(f.id)}`, { method: 'DELETE' });
            toast('已删除收藏');
            loadFavorites();
          });
        }
        box.appendChild(card);
      });
    } catch (err) { toast(err.message); }
  }

  // ==================== View 5: Contribute / Worker Keys ====================
  function buildNodeConfigObject() {
    return {
      hub: getHubBaseUrl(),
      key: state.latestKey || '',
      name: state.latestKeyLabel || `${state.boot?.user?.username || '我的'}主力显卡`,
      comfy_url: 'http://127.0.0.1:8188',
      ollama_url: 'http://127.0.0.1:11434',
      no_ollama: false,
      allow_nsfw: false,
      owner_guard: true,
      max_gpu_util: 65,
      min_free_vram_gb: 2.5,
      max_loras: 0,
      allowed_recipes: [],
      exclude_loras: [],
      exclude_unets: [],
    };
  }

  function downloadNodeConfig() {
    const cfg = buildNodeConfigObject();
    const blob = new Blob([JSON.stringify(cfg, null, 2)], { type: 'application/json;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'comfyparty-node.json';
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
    toast(cfg.key ? '已下载含密钥的配置文件，直接拖进 18289 即可上线' : '已下载预填中转站址的配置模板（导入后填密钥即可）');
  }

  function updateWorkerCmdPreview() {
    const hubUrl = getHubBaseUrl();
    const keyPart = state.latestKey ? ` --key "${state.latestKey}"` : ' --key "填你生成的cpw_密钥"';
    const namePart = ` --name "${state.latestKeyLabel || '我的主力显卡'}"`;
    $('workerCmdBox').textContent = `python comfy_worker.py --hub "${hubUrl}"${keyPart}${namePart} --exclude-loras "private_face"`;

    const dlLink = $('dlWorkerBtn');
    if (dlLink) dlLink.href = `./api/worker-script?hub=${encodeURIComponent(hubUrl)}`;
    const hubChip = $('contribHubChip');
    if (hubChip) hubChip.querySelector('span').textContent = `中转：${hubUrl.replace(/^https?:\/\//, '')}`;

    const includeKey = Boolean($('aiPromptWithKey')?.checked && state.latestKey);
    const keyLine = includeKey ? state.latestKey : '<粘贴我在网页刚生成的 cpw_ 密钥>';
    const nodeName = state.latestKeyLabel || `${state.boot?.user?.username || '我的'}显卡节点`;
    $('aiPromptBox').textContent =
      `请先阅读开源仓库 https://github.com/xzhouzhou758/comfy-party 的 README.md 和 AGENTS.md，帮我把本机闲置显卡接入共享算力站：\n` +
      `- 公网中转地址（本机无需公网 IP）：${hubUrl}\n` +
      `- 节点接入密钥：${keyLine}\n` +
      `- 节点展示昵称：${nodeName}\n` +
      `请按以下步骤帮我完成：\n` +
      `1. 检查本机 ComfyUI (8188) 与 Ollama (11434)；如果本机还没有生图模型，先用仓库里的 worker/setup_models.py 帮我一键补齐入门模型与原生工作流；\n` +
      `2. 扫描本机已有 LoRA，把疑似私人人脸或私有微调 LoRA 列给我确认，通过 exclude_loras 物理屏蔽绝不上报；\n` +
      `3. 生成本地 worker.local.json，启动零依赖 comfy_worker.py（保留 127.0.0.1:18289 一键上下线面板）并验证节点成功上线。`;
  }

  async function loadWorkerKeys() {
    updateWorkerCmdPreview();
    try {
      const d = await api('./api/worker-keys');
      const tb = $('keysTbody');
      const rows = d.keys || [];
      if (!rows.length) {
        tb.innerHTML = `<tr><td colspan="5" style="text-align:center;color:var(--faint);padding:18px">还没有节点密钥，在上方输入昵称点「生成密钥」即可</td></tr>`;
        return;
      }
      tb.innerHTML = '';
      rows.forEach((k) => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
          <td title="${escHtml(k.label)}">${escHtml(k.label)}</td>
          <td class="mono">${escHtml(k.key_prefix)}</td>
          <td class="mono">${k.jobs_completed} 张</td>
          <td><span class="chip ${k.revoked ? 'bad' : 'good'}">${k.revoked ? '已吊销' : '有效'}</span></td>
          <td>${k.revoked ? '--' : `<button class="btn sm danger">吊销</button>`}</td>
        `;
        const btn = tr.querySelector('button');
        if (btn) {
          btn.addEventListener('click', async () => {
            if (!confirm(`确定吊销「${k.label}」的接入密钥？`)) return;
            await api(`./api/worker-keys/${encodeURIComponent(k.id)}`, { method: 'DELETE' });
            toast('已吊销该密钥');
            loadWorkerKeys();
          });
        }
        tb.appendChild(tr);
      });
    } catch (err) { toast(err.message); }
  }

  $('createKeyBtn').addEventListener('click', async () => {
    const label = $('newKeyLabel').value.trim() || `${state.boot?.user?.username || '我'}的显卡`;
    try {
      const d = await api('./api/worker-keys', { method: 'POST', body: JSON.stringify({ label }) });
      state.latestKey = d.key.key;
      state.latestKeyLabel = d.key.label;
      $('freshKeyBox').style.display = 'flex';
      $('freshKeyVal').textContent = d.key.key;
      $('newKeyLabel').value = '';
      updateWorkerCmdPreview();
      loadWorkerKeys();
      toast('密钥已生成！可直接点下方按钮下载预配好的配置文件');
    } catch (err) { toast(err.message); }
  });

  $('copyFreshKeyBtn').addEventListener('click', async () => {
    if (!state.latestKey) return;
    try { await navigator.clipboard.writeText(state.latestKey); toast('已复制完整密钥'); } catch {}
  });
  $('downloadFreshCfgBtn').addEventListener('click', downloadNodeConfig);
  $('dlConfigBtn').addEventListener('click', downloadNodeConfig);
  $('aiPromptWithKey').addEventListener('change', updateWorkerCmdPreview);
  $('copyAiPromptBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('aiPromptBox').textContent); toast('已复制提示词，直接发给你的本地 AI 即可'); } catch {}
  });
  $('copyWorkerCmdBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('workerCmdBox').textContent); toast('已复制启动命令'); } catch {}
  });
  $('copyCheckCmdBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText('python comfy_worker.py --check-models'); toast('已复制模型自检命令'); } catch {}
  });
  $('copySetupCmdBtn').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('setupCmdBox').textContent); toast('已复制新手模型补齐命令'); } catch {}
  });

  // ==================== SSE Live Events ====================
  function connectSSE() {
    const es = new EventSource('./api/events');
    es.addEventListener('nodes', (e) => {
      try {
        const d = JSON.parse(e.data);
        state.workers = d.workers || [];
        updateHeaderAndSidebar();
        renderRecipePills();
        renderWorkerAndModelSelectors(false);
        if ($('view-nodes').classList.contains('active')) renderNodesView();
      } catch {}
    });
    es.addEventListener('job', (e) => {
      try {
        const job = JSON.parse(e.data);
        renderJobState(job);
      } catch {}
    });
    es.addEventListener('gallery_new', () => {
      if ($('view-gallery').classList.contains('active')) loadGallery();
    });
    es.onerror = () => {
      es.close();
      setTimeout(connectSSE, 3500);
    };
  }

  // ==================== Bootstrap ====================
  async function init() {
    try {
      const d = await api('./api/bootstrap');
      state.boot = d;
      state.workers = d.workers || [];
      state.recipes = d.recipes || [];

      document.title = d.site_title || 'ComfyParty';
      $('brandName').textContent = (d.site_title || 'ComfyParty').split('·')[0].trim();
      $('topUserChip').textContent = `👤 ${d.user.username}`;
      if (d.portal_home_url) {
        $('portalBackBtn').href = d.portal_home_url;
        $('portalBackBtn').style.display = 'inline-flex';
      }
      if (d.auth_mode === 'token') {
        $('logoutBtn').style.display = 'inline-flex';
        $('logoutBtn').addEventListener('click', async () => {
          await api('./api/auth/logout', { method: 'POST' });
          location.href = './login';
        });
      }
      if (d.storage) $('sideStorage').textContent = `${d.storage.used_mb} MB`;

      const styleSel = $('styleSelect');
      styleSel.innerHTML = '';
      (d.styles || []).forEach((s) => {
        const o = document.createElement('option');
        o.value = s; o.textContent = s;
        styleSel.appendChild(o);
      });

      updateHeaderAndSidebar();
      const firstReady = state.recipes.find((r) => r.online_nodes > 0) || state.recipes[0];
      if (firstReady) selectRecipe(firstReady.id, true);
      updateWorkerCmdPreview();
      connectSSE();
    } catch (err) {
      toast(err.message, 4000);
    }
  }

  init();
})();
